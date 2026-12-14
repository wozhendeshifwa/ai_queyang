using System;
using System.IO;
using System.Collections.Generic;
using System.Text;
using System.Security.Cryptography;
using HarmonyLib;
using Klei.CustomSettings;
using Row = System.Collections.Generic.Dictionary<string, object>;

namespace OniBridge
{
    public sealed class LabMod : KMod.UserMod2
    {
        public override void OnLoad(Harmony harmony) { base.OnLoad(harmony); }
    }

    [HarmonyPatch(typeof(MainMenu), "ResumeGame")]
    internal static class NoAutoResume
    {
        private static bool Prefix() { return Startup.CanResume; }
    }

    [HarmonyPatch(typeof(MainMenu), "Update")]
    internal static class ImportCopy
    {
        internal static bool Requested { get; private set; }
        private static void Postfix()
        {
            try
            {
                string folder = Startup.TakeFolder();
                if (folder == null || KleiVersion.ChangeList.ToString() != "766861") return;
                string path = Trial.Copy;
                if (String.IsNullOrEmpty(path)) return;
                var setup = new Setup(Trial.Token,
                    File.ReadAllText(Path.Combine(folder, "plan")), "game");
                if (setup.Sandbox || !Path.IsPathRooted(path) || SaveLoader.IsSaveCloud(path) ||
                    !Trial.Local(Path.GetDirectoryName(path)) || Path.GetFileName(path) != "snapshot.sav" ||
                    new DirectoryInfo(Path.GetDirectoryName(path)).Name != setup.Arm ||
                    (File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0 ||
                    NativeWorld.CopyDigest(path) != setup.Start) return;
                Requested = true;
                LoadScreen.DoLoad(path);
            }
            catch (Exception)
            {
                UnityEngine.Debug.LogWarning("Lab copy unavailable. The lab will not retry.");
            }
        }
    }

    [HarmonyPatch(typeof(Game), "Update")]
    internal static class LabDriver
    {
        private static Trial trial;
        private static bool stopped;
        internal static NativeWorld World;

        private static void Postfix()
        {
            if (stopped) return;
            try
            {
                if (trial == null)
                {
                    if (Trial.Token == null)
                    { stopped = true; return; }
                    if (!NativeWorld.LabReady()) return;
                    World = new NativeWorld();
                    trial = Trial.Open(World);
                    if (trial == null) { stopped = true; return; }
                }
                trial.Frame();
                if (trial.Acknowledged)
                {
                    stopped = true;
                    UnityEngine.Application.Quit();
                }
            }
            catch (Exception)
            {
                stopped = true;
                try { if (trial != null) trial.Stop("game_error"); }
                catch (IOException) { }
                UnityEngine.Debug.LogWarning("Disposable lab stopped. Do not replay this session.");
            }
        }
    }

    [HarmonyPatch(typeof(Game), "SetIsLoading")]
    internal static class LabLoading
    {
        private static void Prefix() { if (LabDriver.World != null) LabDriver.World.Invalidate(); }
    }

    [HarmonyPatch(typeof(Game), "OnCleanUp")]
    internal static class LabCleanup
    {
        private static void Prefix() { if (LabDriver.World != null) LabDriver.World.Invalidate(); }
    }

    [HarmonyPatch(typeof(SpeedControlScreen), "Pause")]
    internal static class LabPause
    {
        private static void Prefix() { if (LabDriver.World != null) LabDriver.World.OnPauseChange(); }
    }

    [HarmonyPatch(typeof(SpeedControlScreen), "Unpause")]
    internal static class LabResume
    {
        private static void Prefix() { if (LabDriver.World != null) LabDriver.World.OnPauseChange(); }
    }

    public sealed partial class NativeWorld : ITrialWorld
    {
        private Func<Row> receipt;
        private bool placed;
        string ITrialWorld.LocalSave { get { return SaveLoader.GetActiveSaveFilePath(); } }

        internal static bool LabReady()
        {
            return Game.Instance != null && Game.Instance.GameStarted() && !Game.Instance.IsLoading() &&
                Grid.IsInitialized() && SaveGame.Instance != null && GameClock.Instance != null &&
                ClusterManager.Instance != null && ClusterManager.Instance.activeWorld != null &&
                SpeedControlScreen.Instance != null && !SpeedControlScreen.Instance.IsPaused &&
                SaveLoader.Instance != null && !String.IsNullOrEmpty(SaveLoader.GetActiveSaveFilePath()) &&
                CustomGameSettings.Instance != null &&
                (String.IsNullOrEmpty(Trial.Copy) || (PlanScreen.Instance != null &&
                    Research.Instance != null && ClusterManager.Instance.activeWorld.worldInventory != null &&
                    ClusterManager.Instance.activeWorld.worldInventory.HasValidCount)) &&
                (!SaveGame.Instance.sandboxEnabled || Game.Instance.SandboxModeActive);
        }

        bool ITrialWorld.Safe(Setup plan)
        {
            string copy = Trial.Copy;
            bool fresh = plan.Sandbox || (plan.Survey && String.IsNullOrEmpty(copy));
            if (invalidated || PauseChanges != 0 || Game.Instance != game || game.IsLoading() ||
                !game.GameStarted() || !Grid.IsInitialized() || SaveGame.Instance != save ||
                GameClock.Instance != clock || SpeedControlScreen.Instance != controls ||
                ClusterManager.Instance.activeWorld != active || Emergency ||
                KleiVersion.ChangeList.ToString() != "766861" ||
                game.FastWorkersModeActive || DebugHandler.InstantBuildMode ||
                save.sandboxEnabled != plan.Sandbox || game.SandboxModeActive != plan.Sandbox ||
                SaveLoader.Instance.loadedFromSave == fresh ||
                CustomGameSettings.Instance.GetCurrentQualitySettingLevelId(
                    CustomGameSettingConfigs.SaveToCloud) != "Disabled") return false;
            string path = SaveLoader.GetActiveSaveFilePath();
            if (String.IsNullOrEmpty(path) || SaveLoader.IsSaveCloud(path)) return false;
            if (fresh) return String.IsNullOrEmpty(copy);
            return ImportCopy.Requested && !String.IsNullOrEmpty(copy) && String.Equals(Path.GetFullPath(path),
                Path.GetFullPath(copy), StringComparison.OrdinalIgnoreCase) &&
                Path.GetFileName(copy) == "snapshot.sav" &&
                new DirectoryInfo(Path.GetDirectoryName(copy)).Name == plan.Arm;
        }

        internal static string CopyDigest(string path)
        {
            using (var sha = SHA256.Create())
            using (var file = File.OpenRead(path))
                return BitConverter.ToString(sha.ComputeHash(file)).Replace("-", "").ToLowerInvariant();
        }

        string ITrialWorld.Origin(Setup plan)
        {
            if (!plan.Sandbox) return CopyDigest(SaveLoader.GetActiveSaveFilePath());
            using (var sha = SHA256.Create())
                return BitConverter.ToString(sha.ComputeHash(Encoding.UTF8.GetBytes(
                    CustomGameSettings.Instance.GetSettingsCoordinate()))).Replace("-", "").ToLowerInvariant();
        }

        private static Order Diffuser(Setup plan)
        {
            return new Order(plan.Build, MineralDeoxidizerConfig.ID, plan.Material);
        }

        private static bool Barrier(int cell)
        {
            return Grid.Solid[cell] && !Grid.Foundation[cell] &&
                !Diggable.Undiggable(Grid.Element[cell]) &&
                Grid.Objects[cell, (int)ObjectLayer.Building] == null;
        }

        // A queued wire or another powered circuit cannot power this proposed building.
        private Row Supply(int cell)
        {
            var go = Grid.Objects[cell, (int)ObjectLayer.Wire];
            if (go == null || game.circuitManager == null) return null;
            var wire = go.GetComponent<Wire>();
            var built = go.GetComponent<BuildingComplete>();
            if (built == null || built.Def.PrefabID != WireConfig.ID || wire == null ||
                !wire.IsConnected || wire.IsDisconnected() || (int)wire.GetWireConnections() == 0)
                return null;
            var circuit = game.circuitManager;
            ushort id = circuit.GetCircuitID(cell);
            if (id == CircuitManager.INVALID_ID || wire.NetworkID != id) return null;
            bool live = false;
            foreach (var building in Components.BuildingCompletes.GetWorldItems(active.id, false))
            {
                var consumer = building.GetComponent<EnergyConsumer>();
                if (consumer != null && consumer.IsConnected && consumer.CircuitID == id &&
                    consumer.HasWire && consumer.IsPowered) { live = true; break; }
            }
            if (!live) return null;
            float load = circuit.GetWattsNeededWhenActive(id);
            float safe = circuit.GetMaxSafeWattageForCircuit(id);
            float watts = Assets.GetBuildingDef(MineralDeoxidizerConfig.ID).EnergyConsumptionWhenActive;
            float joules = circuit.GetJoulesAvailableOnCircuit(id);
            float generated = circuit.GetWattsGeneratedByCircuit(id);
            if (!(load >= 0 && watts > 0 && safe >= load + watts &&
                  (joules > 0 || generated >= load + watts))) return null;
            return new Row { { "cell", cell }, { "powered", true }, { "stored_j", joules },
                { "generated_w", generated }, { "load_w", load }, { "safe_w", safe },
                { "additional_w", watts } };
        }

        private IEnumerable<Order> DiffuserSites()
        {
            var def = Unlocked(MineralDeoxidizerConfig.ID);
            if (def == null) yield break;
            foreach (var material in Materials(def))
            {
                foreach (var b in Components.BuildingCompletes.GetWorldItems(active.id, false))
                {
                    if (b.Def == null || b.Def.PrefabID != WireConfig.ID) continue;
                    var order = new Order(b.GetCell(), MineralDeoxidizerConfig.ID, material.Name);
                    if (Check(order) == null) yield return order;
                }
                // The footprint and electrical requirements do not vary by metal.
                yield break;
            }
        }

        private Row Candidate(int cell, Order build, Row supply)
        {
            if (!Site(cell) || !Grid.IsCellOffsetValid(cell, CellOffset.down)) return null;
            int lower = Grid.CellBelow(cell);
            int origin = build == null ? cell : build.Cell;
            if (!Grid.IsCellOffsetValid(origin, CellOffset.up)) return null;
            int gas = Grid.CellAbove(origin);
            if (!Site(gas) || !Site(lower) || !Grid.Element[gas].IsGas || !Grid.Element[lower].IsGas)
                return null;
            var target = Target(cell);
            var site = new Row { { "gas_cell", gas }, { "barrier_cell", cell }, { "lower_cell", lower } };
            var entry = new Row { { "site", site }, { "context", new Row {
                { "passage", target["passage"] }, { "lower_co2", target["lower_co2"] }
            } }, { "gas", Inspect(gas) }, { "barrier", target }, { "lower", Inspect(lower) } };
            if (build != null)
            {
                site["build_cell"] = build.Cell;
                site["material"] = build.Material;
                entry["supply"] = supply;
            }
            return entry;
        }

        Row ITrialWorld.Survey(Setup plan)
        {
            var obs = Observe();
            var metrics = (Row)obs["metrics"];
            var sites = new List<Row>();
            var missing = new List<string>();
            if (plan.Sandbox)
            {
                for (int cell = 0; cell < Grid.CellCount && sites.Count < 8; ++cell)
                {
                    if (!Site(cell) || !Barrier(cell)) continue;
                    var entry = Candidate(cell, null, null);
                    if (entry != null) sites.Add(entry);
                }
            }
            else
            {
                if (!metrics.ContainsKey("power_ok") || !(bool)metrics["power_ok"]) missing.Add("no_power");
                if (!metrics.ContainsKey("algae_kg") || Convert.ToDouble(metrics["algae_kg"]) < 33)
                    missing.Add("insufficient_algae");
                bool possible = false, wired = false;
                foreach (var order in DiffuserSites())
                {
                    possible = true;
                    var supply = Supply(order.Cell);
                    if (supply == null) continue;
                    wired = true;
                    // Freeze the outlet directly above the base. Take passage and lower CO2
                    // from a neighbouring column, not the solid foundation under the machine.
                    foreach (int x in new[] { 1, -1 })
                    {
                        if (!Grid.IsCellOffsetValid(order.Cell, x, 1)) continue;
                        var entry = Candidate(Grid.OffsetCell(order.Cell, x, 1), order, supply);
                        if (entry != null) { sites.Add(entry); break; }
                    }
                    if (sites.Count == 8) break;
                }
                if (!possible) missing.Add("no_diffuser_site");
                else if (!wired) missing.Add("no_powered_diffuser_site");
                // Prefer outlets with lower local pressure, before any intervention.
                sites.Sort((a, b) => Convert.ToDouble(((Row)a["gas"])["mass_kg"])
                    .CompareTo(Convert.ToDouble(((Row)b["gas"])["mass_kg"])));
            }
            if (sites.Count == 0) missing.Add("no_measurement_site");
            return new Row {
                { "version", obs["version"] }, { "metrics", metrics }, { "sites", sites },
                { "missing", missing }, { "coordinate", CustomGameSettings.Instance.GetSettingsCoordinate() }
            };
        }

        Row ITrialWorld.State(Setup plan)
        {
            var top = Target(plan.Gas);
            var barrier = Target(plan.Barrier);
            var lower = Target(plan.Lower);
            if (top == null || barrier == null || lower == null ||
                Grid.CellBelow(plan.Barrier) != plan.Lower ||
                !(bool)top["gas"] || !(bool)lower["gas"] || !barrier.ContainsKey("lower_co2")) return null;
            var obs = Observe();
            var metrics = (Row)obs["metrics"];
            var state = new Row {
                { "gas", top }, { "barrier", barrier }, { "lower", lower },
                { "version", obs["version"] }, { "active_world", obs["active_world"] },
                { "metrics", metrics }, { "context", new Row {
                    { "passage", barrier["passage"] }, { "lower_co2", barrier["lower_co2"] }
                } }
            };
            if (plan.Sandbox)
            {
                if (Grid.CellAbove(plan.Barrier) != plan.Gas || !Barrier(plan.Barrier)) return null;
            }
            else
            {
                if (Check(Diffuser(plan)) != null || !metrics.ContainsKey("power_ok") ||
                    !(bool)metrics["power_ok"] || !metrics.ContainsKey("algae_kg") ||
                    Convert.ToDouble(metrics["algae_kg"]) < 33) return null;
                int side = plan.Barrier - plan.Gas;
                if (Grid.CellAbove(plan.Build) != plan.Gas || Math.Abs(side) != 1 ||
                    !Grid.IsCellOffsetValid(plan.Build, side, 1) ||
                    Grid.OffsetCell(plan.Build, side, 1) != plan.Barrier ||
                    !Site(plan.Gas) || !Site(plan.Lower) || !Site(plan.Barrier)) return null;
                var supply = Supply(plan.Build);
                if (supply == null) return null;
                state["supply"] = supply;
                state["build"] = Target(plan.Build);
                state["resources_kg"] = obs["resources_kg"];
            }
            return state;
        }

        void ITrialWorld.Apply(Setup plan)
        {
            if (!plan.Sandbox)
            {
                // Reuse the normal game's checks, placement and construction receipt.
                receipt = Submit(Diffuser(plan));
                return;
            }
            // Sandbox only: clear exactly one natural tile, then wait for simulation readback.
            SimMessages.ReplaceElement(plan.Barrier, SimHashes.Vacuum,
                CellEventLogger.Instance.SandBoxTool, 0f, 293.15f, 255, 0, -1);
        }

        Row ITrialWorld.DiffuserOutput(Setup plan)
        {
            foreach (var b in Components.BuildingCompletes.GetWorldItems(active.id, false))
            {
                if (b.GetCell() != plan.Build || b.Def.PrefabID != MineralDeoxidizerConfig.ID) continue;
                var power = b.GetComponent<EnergyConsumer>();
                var operation = b.GetComponent<Operational>();
                var converter = b.GetComponent<ElementConverter>();
                if (power == null || operation == null || converter == null ||
                    converter.outputElements == null || converter.outputElements.Length != 1) return null;
                var outlet = converter.outputElements[0];
                if (outlet.elementHash != SimHashes.Oxygen || outlet.storeOutput ||
                    outlet.outputElementOffset.x != 0 || outlet.outputElementOffset.y != 1) return null;
                return new Row {
                    { "cell", b.GetCell() }, { "output_cell", Grid.CellAbove(b.GetCell()) },
                    { "connected", power.IsConnected && power.HasWire && power.PowerCell == plan.Build &&
                        game.circuitManager.GetCircuitID(plan.Build) == power.CircuitID },
                    { "powered", power.IsPowered },
                    { "active", operation.IsOperational && operation.IsActive && outlet.IsActive },
                    { "oxygen_kg_s", converter.AverageConvertRate }
                };
            }
            return null;
        }

        string ITrialWorld.Readback(Setup plan)
        {
            if (!plan.Sandbox) return receipt == null ? "unknown" : (string)receipt()["status"];
            int cell = plan.Barrier;
            if (!Loaded(cell) || Grid.WorldIdx[cell] != active.id) return "unknown";
            var def = Assets.GetBuildingDef(GasPermeableMembraneConfig.ID);
            if (!placed)
            {
                if (Grid.Solid[cell]) return "accepted";
                if (Grid.Objects[cell, (int)def.ObjectLayer] != null) return "unknown";
                placed = true;
                def.Build(cell, def.InitialOrientation, null,
                    def.DefaultElementsWithPrimary(new Tag("Cuprite")), 293.15f, false);
            }
            foreach (var b in Components.BuildingCompletes.GetWorldItems(active.id, false))
                if (b.GetCell() == cell && b.Def == def && b.PlacementCellsContainCell(cell))
                    return "completed";
            return "accepted";
        }
    }
}
