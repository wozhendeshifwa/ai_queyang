using System;
using System.Collections.Generic;
using System.Reflection;
using Row = System.Collections.Generic.Dictionary<string, object>;

namespace OniBridge
{
    public sealed partial class NativeWorld : IWireSites
    {
        IWirePlan IWireSites.Survey(int first, int last)
        {
            return new WirePlan(first, last, ReadWire, WireAvailability,
                () => ConnectExisting(first, last), () => Tick);
        }

        private static int? Circuit(ushort id)
        {
            return id == ushort.MaxValue ? (int?)null : id;
        }

        private static Row Device(int cell)
        {
            var go = Grid.Objects[cell, (int)ObjectLayer.Building];
            if (go == null) return null;
            var building = go.GetComponent<BuildingComplete>();
            if (building == null || building.Def == null) return null;
            var device = new Row {
                { "building", building.Def.PrefabID }, { "cell", building.GetCell() }, { "power_cell", cell }
            };
            var op = go.GetComponent<Operational>();
            if (op != null)
            {
                device["operational"] = op.IsOperational;
                device["active"] = op.IsActive;
            }
            var load = go.GetComponent<EnergyConsumer>();
            var generator = go.GetComponent<Generator>();
            var battery = go.GetComponent<Battery>();
            if (load != null && load.PowerCell == cell && !load.IsVirtual)
            {
                device["circuit"] = Circuit(load.CircuitID);
                device["powered"] = load.IsPowered;
                Number(device, "watts_used", load.WattsUsed);
                Number(device, "watts_needed", load.WattsNeededWhenActive);
            }
            else if (generator != null && generator.PowerCell == cell && !generator.IsVirtual)
            {
                device["circuit"] = Circuit(generator.CircuitID);
                device["producing"] = generator.IsProducingPower();
                Number(device, "joules", generator.JoulesAvailable);
            }
            else if (battery != null && battery.PowerCell == cell && !battery.IsVirtual)
            {
                device["circuit"] = Circuit(battery.CircuitID);
                Number(device, "joules", battery.JoulesAvailable);
                Number(device, "capacity", battery.Capacity);
            }
            else return null;
            return device;
        }

        private WirePart ReadWire(int cell)
        {
            var xy = Grid.CellToXY(cell);
            var part = new WirePart { X = xy.x, Y = xy.y };
            if (!Site(cell)) { part.Fault = "hidden_wire"; return part; }
            part.Device = Device(cell);
            var obj = Grid.Objects[cell, (int)ObjectLayer.Wire];
            if (obj == null || obj != Grid.Objects[cell, (int)ObjectLayer.WireTile])
            {
                part.Fault = "missing_wire";
                return part;
            }
            var wire = obj.GetComponent<Wire>();
            var building = obj.GetComponent<BuildingComplete>();
            var graph = obj.GetComponent<KAnimGraphTileVisualizer>();
            if (wire == null || graph == null || !graph.isPhysicalBuilding || building == null ||
                building.Def == null || building.Def.PrefabID != WireConfig.ID ||
                building.GetCell() != cell || building.primaryElement == null ||
                building.primaryElement.Element == null || game.electricalConduitSystem == null ||
                game.circuitManager == null)
            {
                part.Fault = "unsupported_wire";
                return part;
            }
            part.Identity = obj.GetInstanceID();
            part.Material = building.primaryElement.Element.tag.Name;
            var directions = wire.GetWireConnections();
            part.Left = (directions & UtilityConnections.Left) != 0;
            part.Right = (directions & UtilityConnections.Right) != 0;
            part.Branch = (directions & (UtilityConnections.Up | UtilityConnections.Down)) != 0;
            part.Circuit = Circuit(game.circuitManager.GetCircuitID(cell));
            var hp = obj.GetComponent<BuildingHP>();
            var removal = obj.GetComponent<Deconstructable>();
            if (wire.IsDisconnected() || (hp != null && hp.IsBroken) ||
                (removal != null && removal.IsMarkedForDeconstruction()) ||
                Grid.Objects[cell, (int)ObjectLayer.ReplacementWire] != null)
                part.Fault = "wire_unavailable";
            else if (graph.connectionManager != game.electricalConduitSystem ||
                     directions != graph.Connections ||
                     directions != game.electricalConduitSystem.GetConnections(cell, false))
                part.Fault = "wire_preview";
            else if (!Reachable(cell, Neighbours)) part.Fault = "unreachable";
            return part;
        }

        private string WireAvailability()
        {
            if (!Current || Emergency || Paused || game.SaveToCloudActive) return "unsafe_wire_world";
            var tool = UtilityBuildTool.Instance;
            var player = PlayerController.Instance;
            if (KleiVersion.ChangeList.ToString() != "766861" || tool == null || player == null ||
                ResourceRemainingDisplayScreen.instance == null) return "wire_tool_unsupported";
            if (!player.IsUsingDefaultTool() || player.IsDragging() || tool.Dragging) return "wire_tool_busy";
            var def = MenuDefinition(WireConfig.ID);
            if (def == null) return "locked";
            if (def.ObjectLayer != ObjectLayer.Wire || def.TileLayer != ObjectLayer.WireTile ||
                def.ReplacementLayer != ObjectLayer.ReplacementWire) return "unsupported_wire";
            return null;
        }

        private bool ConnectExisting(int first, int last)
        {
            var tool = UtilityBuildTool.Instance;
            var def = Assets.GetBuildingDef(WireConfig.ID);
            var tile = Grid.Objects[first, (int)def.TileLayer].GetComponent<BuildingComplete>();
            var tag = tile.primaryElement.Element.tag;
            if (!tile.primaryElement.Element.HasTag(new Tag(def.MaterialCategory[0]))) return false;
            // BuildPath also handles vacant sites and replacements. Prove that
            // every tile is the same finished definition and material first.
            for (int cell = first; cell <= last; ++cell)
            {
                var existing = Grid.Objects[cell, (int)def.TileLayer].GetComponent<BuildingComplete>();
                if (existing == null || existing.Def != def ||
                    existing.primaryElement.Element.tag != tag) return false;
            }
            try { return WireTool.Apply(tool, def, tag, first, last, game.electricalConduitSystem); }
            catch (TargetInvocationException) { return false; }
        }
    }

    // The subclass only names the game's protected PathNode. No component is
    // created or activated. The instance remains under the player's control.
    internal sealed class WireTool : UtilityBuildTool
    {
        private const BindingFlags Fields = BindingFlags.Instance | BindingFlags.NonPublic |
                                            BindingFlags.DeclaredOnly;

        internal static bool Apply(UtilityBuildTool tool, BuildingDef plan, Tag material,
                                   int first, int last, IUtilityNetworkMgr manager)
        {
            // These are private tool inputs in build 766861. Never write a
            // network, visualizer, power flag or construction record here.
            var type = typeof(BaseUtilityBuildTool);
            var check = type.GetMethod("CheckValidPathPiece", Fields, null, new[] { typeof(int) }, null);
            var build = type.GetMethod("BuildPath", Fields, null, Type.EmptyTypes, null);
            var fields = new[] {
                type.GetField("def", Fields), type.GetField("selectedElements", Fields),
                type.GetField("path", Fields), type.GetField("conduitMgr", Fields),
                typeof(UtilityBuildTool).GetField("lastPathHead", Fields)
            };
            if (check == null || build == null || check.ReturnType != typeof(bool) ||
                build.ReturnType != typeof(void) || Array.Exists(fields, field => field == null))
                return false;
            var backup = Array.ConvertAll(fields, field => field.GetValue(tool));
            if (backup[2] == null || ((List<PathNode>)backup[2]).Count != 0) return false;
            var nodes = new List<PathNode>();
            object[] inputs = { plan, plan.DefaultElementsWithPrimary(material), nodes, manager, -1 };
            try
            {
                for (int i = 0; i < fields.Length; ++i) fields[i].SetValue(tool, inputs[i]);
                for (int cell = first; cell <= last; ++cell)
                {
                    if (!(bool)check.Invoke(tool, new object[] { cell })) return false;
                    if (cell != first)
                    {
                        string reason;
                        if (!manager.CanAddConnection(UtilityConnections.Right, cell - 1, false, out reason) ||
                            !manager.CanAddConnection(UtilityConnections.Left, cell, false, out reason))
                            return false;
                    }
                    nodes.Add(new PathNode { cell = cell, valid = true });
                }
                build.Invoke(tool, null);
                return true;
            }
            finally
            {
                for (int i = fields.Length - 1; i >= 0; --i) fields[i].SetValue(tool, backup[i]);
            }
        }
    }
}
