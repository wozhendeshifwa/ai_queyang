using System;
using System.Collections.Generic;
using Row = System.Collections.Generic.Dictionary<string, object>;

namespace OniBridge
{
    public sealed partial class NativeWorld
    {
        private static readonly string[] Blueprints = {
            BedConfig.ID, GasPermeableMembraneConfig.ID, MineralDeoxidizerConfig.ID
        };
        private static readonly CellOffset[] Neighbours = {
            CellOffset.left, CellOffset.right, CellOffset.up, CellOffset.down
        };

        // A focused observation lets the controller inspect any desired site. The
        // default search is deliberately bounded even on a large mature colony.
        private IEnumerable<int> Sites(int? focus)
        {
            if (focus.HasValue) { yield return focus.Value; yield break; }
            var seen = new HashSet<int>();
            foreach (var m in Components.LiveMinionIdentities.GetWorldItems(active.id, false))
            {
                int origin = Grid.PosToCell(m);
                if (!Loaded(origin)) continue;
                foreach (int x in new[] { 0, 1, -1, 2, -2, 3, -3, 4, -4, 5, -5 })
                foreach (int y in new[] { 0, -1, 1 })
                {
                    if (!Grid.IsCellOffsetValid(origin, x, y)) continue;
                    int cell = Grid.OffsetCell(origin, x, y);
                    if (seen.Add(cell)) yield return cell;
                    if (seen.Count == 64) yield break;
                }
            }
        }

        private bool Site(int cell)
        {
            return Loaded(cell) && Grid.WorldIdx[cell] == active.id && Grid.Visible[cell] > 0;
        }

        private bool Reachable(int cell, IReadOnlyList<CellOffset> offsets)
        {
            if (offsets == null || offsets.Count == 0) return false;
            foreach (var m in Components.LiveMinionIdentities.GetWorldItems(active.id, false))
            {
                var nav = m.GetComponent<Navigator>();
                if (nav != null && nav.CanReach(cell, offsets)) return true;
            }
            return false;
        }

        private BedCell ExpansionCell(int origin, int x, int y)
        {
            if (!Grid.IsCellOffsetValid(origin, x, y)) return BedCell.Unsafe;
            int cell = Grid.OffsetCell(origin, x, y);
            if (!Site(cell) || Grid.Foundation[cell] || !(Grid.Temperature[cell] >= 280 &&
                Grid.Temperature[cell] <= 310)) return BedCell.Unsafe;
            for (int layer = 0; layer < (int)ObjectLayer.NumLayers; ++layer)
                if (Grid.Objects[cell, layer] != null) return BedCell.Unsafe;
            var element = Grid.Element[cell];
            if (!Grid.Solid[cell])
                return element.id == SimHashes.Oxygen && Grid.Mass[cell] >= 0.5f
                    ? BedCell.Oxygen : BedCell.Unsafe;
            if (!element.IsSolid || Diggable.GetDiggable(cell) != null) return BedCell.Unsafe;
            if (element.id == SimHashes.SandStone) return BedCell.Sandstone;
            if (element.id == SimHashes.Dirt || element.id == SimHashes.Granite ||
                element.id == SimHashes.IgneousRock) return BedCell.Ground;
            return BedCell.Unsafe;
        }

        public bool CanClearForBed(int cell)
        {
            if (!Site(cell) || Grid.Element[cell].id != SimHashes.SandStone) return false;
            var bed = Unlocked(BedConfig.ID);
            if (bed == null || bed.WidthInCells != 2 || bed.HeightInCells != 2 ||
                !Grid.Element[cell].HasTag(new Tag(bed.MaterialCategory[0]))) return false;
            var site = Grid.CellToXY(cell);
            foreach (var m in Components.LiveMinionIdentities.GetWorldItems(active.id, false))
            {
                int origin = Grid.PosToCell(m);
                if (!Site(origin)) continue;
                var dupe = Grid.CellToXY(origin);
                if (dupe.y == site.y && Math.Abs(dupe.x - site.x) <= 5)
                    return BedClearance.Fits((x, y) => ExpansionCell(cell, x, y));
            }
            return false;
        }

        private static BuildingDef Unlocked(string id)
        {
            return Array.IndexOf(Blueprints, id) < 0 ? null : MenuDefinition(id);
        }

        private static BuildingDef MenuDefinition(string id)
        {
            if (PlanScreen.Instance == null || Research.Instance == null) return null;
            var def = Assets.GetBuildingDef(id);
            if (def == null || !Game.IsCorrectDlcActiveForCurrentSave(def) ||
                !def.IsAvailable() || !def.ShouldShowInBuildMenu()) return null;
            // The menu indexes a dictionary. While it is still populating, a missing
            // entry means this plan cannot be approved.
            try { if (!PlanScreen.Instance.IsDefBuildable(def)) return null; }
            catch (KeyNotFoundException) { return null; }
            var tech = Db.Get().Techs.TryGetTechForTechItem(id);
            if (tech != null)
            {
                var state = Research.Instance.GetTechInstance(tech.Id);
                if (state == null || !state.IsComplete()) return null;
            }
            else if (id == GasPermeableMembraneConfig.ID) return null;
            if (def.MaterialCategory == null || def.MaterialCategory.Length != 1 ||
                def.Mass == null || def.Mass.Length != 1 || !(def.Mass[0] > 0)) return null;
            return def;
        }

        private IEnumerable<Tag> Materials(BuildingDef def)
        {
            var inv = active.worldInventory;
            if (inv == null || !inv.HasValidCount) yield break;
            foreach (var material in MaterialSelector.GetValidMaterials(new Tag(def.MaterialCategory[0]), true))
            {
                if (inv.GetAmount(material, false) >= def.Mass[0] &&
                    def.MaterialsAvailable(def.DefaultElementsWithPrimary(material), active))
                    yield return material;
            }
        }

        public IEnumerable<Order> Suggest(int? focus)
        {
            var choices = new List<Order>();
            foreach (string id in Blueprints)
            {
                var def = Unlocked(id);
                if (def == null) continue;
                foreach (var material in Materials(def))
                {
                    choices.Add(new Order(0, id, material.Name));
                    if (!focus.HasValue) break;
                }
            }
            foreach (int cell in Sites(focus))
            {
                if (!Site(cell)) continue;
                if (Grid.Solid[cell]) yield return new Order(cell);
                else foreach (var choice in choices)
                    yield return new Order(cell, choice.Building, choice.Material);
            }
        }

        private string Validate(Order order, out BuildingDef def, out Tag material)
        {
            int cell = order.Cell;
            def = null;
            material = default(Tag);
            if (!Current || !Site(cell)) return "invalid_cell";
            if (!Reachable(cell, Neighbours)) return "unreachable";
            if (order.Kind == "dig")
            {
                if (!Grid.Solid[cell] || Grid.Foundation[cell] || !Diggable.IsDiggable(cell) ||
                    Diggable.Undiggable(Grid.Element[cell]) || Diggable.GetDiggable(cell) != null)
                    return "not_diggable";
                if (DigTool.Instance == null || InterfaceTool.ActiveConfig == null ||
                    !(InterfaceTool.ActiveConfig.DigAction is Klei.Input.MarkCellDigAction) ||
                    !DigTool.Instance.IsActiveLayer(ToolParameterMenu.FILTERLAYERS.TILES))
                    return "dig_tool_unavailable";
                return null;
            }
            def = Unlocked(order.Building);
            if (def == null) return "locked";
            bool found = false;
            foreach (var tag in Materials(def))
            {
                if (tag.Name != order.Material) continue;
                material = tag;
                found = true;
                break;
            }
            if (!found) return "short_or_invalid_material";
            foreach (var offset in def.PlacementOffsets)
            {
                if (!Grid.IsCellOffsetValid(cell, offset)) return "invalid_footprint";
                int part = Grid.OffsetCell(cell, offset);
                if (!Site(part) || Grid.Solid[part] || Grid.Objects[part, (int)def.ObjectLayer] != null)
                    return "occupied";
            }
            string reason;
            if (!def.IsValidPlaceLocation(null, cell, def.InitialOrientation, false, out reason, true) ||
                !def.IsValidBuildLocation(null, cell, def.InitialOrientation, false, out reason))
                return "invalid_location";
            return null;
        }

        public string Check(Order order)
        {
            BuildingDef def;
            Tag material;
            return Validate(order, out def, out material);
        }

        public Func<Row> Submit(Order order)
        {
            BuildingDef def;
            Tag material;
            if (Validate(order, out def, out material) != null) return null;
            int cell = order.Cell;
            if (order.Kind == "dig")
            {
                SimHashes original = Grid.Element[cell].id;
                DigTool.PlaceDig(cell, 0);
                var mark = Diggable.GetDiggable(cell);
                if (mark == null || !mark.WillDigTile()) return null;
                var receipt = new DigReadback();
                return () => DigStatus(receipt, mark, cell, original);
            }

            var tags = def.DefaultElementsWithPrimary(material);
            def.TryPlace(null, Grid.CellToPosCBC(cell, Grid.SceneLayer.Building),
                def.InitialOrientation, tags);
            var go = Grid.Objects[cell, (int)def.ObjectLayer];
            if (go == null) return null;
            var site = go.GetComponent<BuildingUnderConstruction>();
            var work = go.GetComponent<Constructable>();
            if (site == null || site.Def != def || work == null ||
                !work.SelectedElementsTags.Contains(material)) return null;
            return () => BuildStatus(site, work, cell, def, material);
        }

        private static Row Status(string status, string reason)
        {
            return new Row { { "status", status }, { "reason", reason } };
        }

        private Row DigStatus(DigReadback receipt, Diggable mark, int cell, SimHashes original)
        {
            if (!Loaded(cell)) return Status("unknown", "cell_unavailable");
            var current = Diggable.GetDiggable(cell);
            bool cleared = !Grid.Solid[cell] && !Grid.Foundation[cell] && Grid.Element[cell].id != original;
            var transition = receipt.Observe(Tick, current != null, current == mark,
                                             current != null && current.WillDigTile(), cleared);
            if (transition != null) return transition;
            bool reachable = current.Reachable;
            var row = reachable ? Status("accepted", "marked") : Status("blocked", "unreachable");
            row["reachable"] = reachable;
            Number(row, "progress", current.GetPercentComplete());
            return row;
        }

        private Row BuildStatus(BuildingUnderConstruction site, Constructable work, int cell,
                                BuildingDef def, Tag material)
        {
            if (site == null || work == null)
            {
                foreach (var b in Components.BuildingCompletes.GetWorldItems(active.id, false))
                {
                    if (b.Def != def || b.Orientation != def.InitialOrientation ||
                        b.GetCell() != cell || !b.PlacementCellsContainCell(cell) ||
                        b.primaryElement == null || b.primaryElement.Element.tag != material) continue;
                    return Status("completed", "building_observed");
                }
                return Status("unknown", "blueprint_lost");
            }
            bool reachable = Reachable(cell, work.GetOffsets(cell));
            var row = reachable ? Status("accepted", "queued") : Status("blocked", "unreachable");
            row["reachable"] = reachable;
            row["working"] = work.GetWorker() != null;
            row["needs_dig"] = work.isDiggingRequired;
            Number(row, "progress", work.GetPercentComplete());
            var storage = site.GetComponent<Storage>();
            var inventory = active.worldInventory;
            if (storage != null && inventory != null && inventory.HasValidCount)
            {
                float delivered = storage.GetAmountAvailable(material);
                Number(row, "delivered_kg", delivered);
                Number(row, "needed_kg", def.Mass[0]);
                // GetAmount already subtracts this blueprint's own MaterialNeeds.
                // For an existing site, compare delivery + total local stock instead.
                if (work.GetWorker() == null &&
                    delivered + inventory.GetTotalAmount(material, false) < def.Mass[0])
                {
                    row["status"] = "blocked";
                    row["reason"] = "short_material";
                }
            }
            return row;
        }
    }
}
