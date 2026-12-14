using System;
using System.Collections.Generic;
using Row = System.Collections.Generic.Dictionary<string, object>;

namespace OniBridge
{
    public sealed partial class NativeWorld : IWorld
    {
        private readonly Game game = Game.Instance;
        private readonly SaveGame save = SaveGame.Instance;
        private readonly GameClock clock = GameClock.Instance;
        private readonly WorldContainer active = ClusterManager.Instance.activeWorld;
        private readonly SpeedControlScreen controls = SpeedControlScreen.Instance;
        private readonly string id = Guid.NewGuid().ToString("N");
        private bool invalidated, changingPause;

        public static bool Ready() { return Readiness() == "world_ready"; }

        internal static string Readiness()
        {
            if (Game.Instance == null) return "wait_game";
            if (!Game.Instance.GameStarted()) return "wait_start";
            if (Game.Instance.IsLoading()) return "wait_loading";
            if (!Grid.IsInitialized()) return "wait_grid";
            if (SaveGame.Instance == null) return "wait_save";
            if (GameClock.Instance == null) return "wait_clock";
            if (ClusterManager.Instance == null) return "wait_cluster";
            if (ClusterManager.Instance.activeWorld == null) return "wait_world";
            if (SpeedControlScreen.Instance == null) return "wait_controls";
            if (SaveGame.Instance.sandboxEnabled) return "sandbox_save";
            if (Game.Instance.SandboxModeActive) return "sandbox_active";
            if (Game.Instance.FastWorkersModeActive) return "fast_workers";
            if (DebugHandler.InstantBuildMode) return "instant_build";
            return "world_ready";
        }

        public bool Current
        {
            get
            {
                return !invalidated && Ready() && Game.Instance == game && SaveGame.Instance == save &&
                    GameClock.Instance == clock && SpeedControlScreen.Instance == controls &&
                    ClusterManager.Instance.activeWorld == active;
            }
        }

        public void Invalidate() { invalidated = true; }
        public string Source { get { return "game"; } }
        public string WorldId { get { return id; } }
        public long Tick { get { return checked((long)Math.Floor(clock.GetTimeAsDouble() * 5)); } }
        public bool Paused { get { return controls.IsPaused; } }
        public long PauseChanges { get; private set; }

        public void OnPauseChange() { if (!changingPause) ++PauseChanges; }

        public void Pause()
        {
            changingPause = true;
            try { controls.Pause(false, false); } finally { changingPause = false; }
        }

        public void Resume()
        {
            changingPause = true;
            try { controls.Unpause(false); } finally { changingPause = false; }
        }

        public int CellCount { get { return Grid.CellCount; } }

        private static bool Loaded(int cell)
        {
            return cell >= 0 && cell < Grid.CellCount && Grid.IsWorldValidCell(cell) &&
                Grid.WorldIdx[cell] != 255 && Grid.Element[cell] != null;
        }

        private static void Number(Row row, string key, double value)
        {
            if (!double.IsInfinity(value) && !double.IsNaN(value) && value >= 0) row[key] = value;
        }

        public Row Inspect(int cell)
        {
            if (!Loaded(cell)) return null;
            var xy = Grid.CellToXY(cell);
            var element = Grid.Element[cell];
            var row = new Row {
                { "cell", cell }, { "x", xy.x }, { "y", xy.y }, { "world_index", Grid.WorldIdx[cell] },
                { "visible", Grid.Visible[cell] }, { "element", element.id.ToString() },
                { "gas", element.IsGas }, { "solid", Grid.Solid[cell] },
                { "foundation", Grid.Foundation[cell] }, { "dupe_passable", Grid.DupePassable[cell] }
            };
            Number(row, "mass_kg", Grid.Mass[cell]);
            Number(row, "temperature_k", Grid.Temperature[cell]);
            return row;
        }

        public Row Target(int cell)
        {
            if (!Loaded(cell) || Grid.WorldIdx[cell] != active.id) return null;
            var target = Inspect(cell);
            target["reachable"] = Reachable(cell, Neighbours);
            target["passage"] = Grid.Solid[cell] ? "closed" : "open";
            if (Grid.IsCellOffsetValid(cell, CellOffset.down))
            {
                int lower = Grid.CellBelow(cell);
                if (Loaded(lower) && Grid.WorldIdx[lower] == active.id && Grid.Element[lower].IsGas)
                {
                    bool co2 = Grid.Element[lower].id == SimHashes.CarbonDioxide;
                    target["lower_co2"] = co2 && Grid.Mass[lower] >= 1 ? "high" : "low";
                    Number(target, "lower_co2_kg", co2 ? Grid.Mass[lower] : 0);
                }
            }
            return target;
        }

        public bool Emergency
        {
            get
            {
                foreach (var m in Components.LiveMinionIdentities.GetWorldItems(active.id, false))
                {
                    var breather = m.GetComponent<OxygenBreather>();
                    var health = m.GetComponent<Health>();
                    if ((breather != null && breather.IsOutOfOxygen) ||
                        (health != null && health.IsIncapacitated())) return true;
                }
                return false;
            }
        }

        private Row Resources()
        {
            var amounts = new Row();
            var inventory = active.worldInventory;
            if (inventory == null || !inventory.HasValidCount) return amounts;
            Number(amounts, "Algae", inventory.GetAmount(GameTags.Algae, false));
            foreach (string id in Blueprints)
            {
                var def = Assets.GetBuildingDef(id);
                if (def == null || def.MaterialCategory == null || def.MaterialCategory.Length != 1)
                    continue;
                var category = new Tag(def.MaterialCategory[0]);
                foreach (var tag in MaterialSelector.GetValidMaterials(category, true))
                    Number(amounts, tag.Name, inventory.GetAmount(tag, false));
            }
            return amounts;
        }

        public Row Observe()
        {
            var dlc = new List<string>(DlcManager.GetActiveDLCIds());
            dlc.Sort(StringComparer.Ordinal);
            var metrics = new Row();
            var resources = Resources();
            var people = new List<Row>();
            var industry = new List<Row>();
            int samples = 0, beds = 0, consumers = 0;
            double oxygen = 0;
            bool power = true;
            foreach (var m in Components.LiveMinionIdentities.GetWorldItems(active.id, false))
            {
                int cell = Grid.PosToCell(m);
                if (!Loaded(cell) || Grid.WorldIdx[cell] != active.id) continue;
                var row = new Row { { "cell", cell } };
                var prefab = m.GetComponent<KPrefabID>();
                if (prefab != null) row["id"] = prefab.InstanceID;
                var breather = m.GetComponent<OxygenBreather>();
                if (breather != null)
                {
                    row["low_oxygen"] = breather.IsLowOxygen();
                    row["out_of_oxygen"] = breather.IsOutOfOxygen;
                }
                var health = m.GetComponent<Health>();
                if (health != null)
                {
                    Number(row, "hit_points", health.hitPoints);
                    row["incapacitated"] = health.IsIncapacitated();
                }
                oxygen += Grid.Element[cell].id == SimHashes.Oxygen ? Grid.Mass[cell] * 1000 : 0;
                ++samples;
                people.Add(row);
            }
            foreach (var b in Components.BuildingCompletes.GetWorldItems(active.id, false))
            {
                if (b.Def == null) continue;
                var row = new Row { { "building", b.Def.PrefabID }, { "cell", b.GetCell() } };
                if (b.Def.PrefabID == BedConfig.ID)
                {
                    ++beds;
                    var bed = b.GetComponent<Sleepable>();
                    if (bed != null) row["in_use"] = bed.GetWorker() != null;
                }
                var operation = b.GetComponent<Operational>();
                if (operation != null)
                {
                    row["operational"] = operation.IsOperational;
                    row["active"] = operation.IsActive;
                }
                var consumer = b.GetComponent<EnergyConsumer>();
                if (consumer != null)
                {
                    row["powered"] = consumer.IsPowered;
                    Number(row, "watts_used", consumer.WattsUsed);
                    Number(row, "watts_needed", consumer.WattsNeededWhenActive);
                    power &= consumer.IsPowered;
                    ++consumers;
                }
                if (consumer != null || b.Def.PrefabID == BedConfig.ID ||
                    b.Def.PrefabID == GasPermeableMembraneConfig.ID) industry.Add(row);
            }
            metrics["dupes"] = people.Count;
            metrics["beds"] = beds;
            if (samples > 0) Number(metrics, "oxygen_g", oxygen / samples);
            if (consumers > 0) metrics["power_ok"] = power;
            var inventory = active.worldInventory;
            if (inventory != null && inventory.HasValidCount)
            {
                if (resources.ContainsKey("Algae")) metrics["algae_kg"] = resources["Algae"];
                var rations = RationTracker.Get();
                if (rations != null)
                    Number(metrics, "food_kcal", rations.CountAmount(new Dictionary<string, float>(),
                        inventory, true) / 1000.0);
            }
            return new Row {
                { "version", KleiVersion.ChangeList + "+" + string.Join("+", dlc.ToArray()) },
                { "cycle", GameUtil.GetCurrentCycle() }, { "active_world", active.id },
                { "cell_count", CellCount }, { "emergency", Emergency }, { "metrics", metrics },
                { "context", new Row { { "lower_co2", "unknown" }, { "passage", "unknown" } } },
                { "duplicants", people }, { "buildings", industry }, { "resources_kg", resources }
            };
        }
    }
}
