using System;
using System.Collections.Generic;
using Row = System.Collections.Generic.Dictionary<string, object>;

namespace OniBridge
{
    // Candidate material names are supplied by the game. Never intern arbitrary incoming tags.
    public sealed class Order
    {
        public readonly int Cell;
        public readonly string Building, Material;
        internal readonly IWirePlan Wire;
        public string Kind { get { return Wire != null ? "connect_wire" : Building == null ? "dig" : "build"; } }

        internal Order(IWirePlan wire) : this(wire.First, null, wire.Material)
        {
            Wire = wire;
        }

        public Order(int cell, string building = null, string material = null)
        {
            Cell = cell;
            Building = building;
            Material = material;
        }

        public Row Describe(string status)
        {
            string id = Kind + "-" + Cell;
            var result = new Row { { "kind", Kind }, { "cell", Cell }, { "status", status } };
            if (Wire != null)
            {
                result["end_cell"] = Wire.Last;
                result["material"] = Material;
                id += "-" + Wire.Last + "-" + Material;
            }
            else if (Building != null)
            {
                result["building"] = Building;
                result["material"] = Material;
                id += "-" + Building + "-" + Material;
            }
            result["id"] = id;
            return result;
        }
    }

    // Only the ordinary game and controlled adapters expose an existing-wire survey.
    internal interface IWireSites
    {
        IWirePlan Survey(int first, int last);
    }

    internal interface IWirePlan
    {
        int First { get; }
        int Last { get; }
        string Material { get; }
        Row Evidence { get; }
        string Check();
        Func<Row> Submit();
    }

    public interface IWorksites
    {
        IEnumerable<Order> Suggest(int? focus);
        string Check(Order order);
        bool CanClearForBed(int cell);
        Func<Row> Submit(Order order);
    }

    internal sealed class DigReadback
    {
        private long? finishingSince;

        public Row Observe(long tick, bool present, bool same, bool tile, bool cleared)
        {
            if (!present)
                return cleared ? Status("completed", "tile_cleared") : Status("unknown", "mark_lost");
            if (!same || (tile && finishingSince.HasValue)) return Status("unknown", "mark_changed");
            if (tile) return null;
            // OnSolidChanged clears the tile flag before OnStopWork destroys the
            // original dig marker. Never treat this flag or progress as completion.
            if (!cleared) return Status("unknown", "mark_changed");
            if (!finishingSince.HasValue) finishingSince = tick;
            if (tick - finishingSince.Value >= 10) return Status("unknown", "mark_not_retired");
            return Status("accepted", "await_mark_removal");
        }

        private static Row Status(string status, string reason)
        {
            return new Row { { "status", status }, { "reason", reason } };
        }
    }

    internal sealed class Orders
    {
        private readonly IWorksites sites;
        private bool wireSubmitted;
        private readonly List<Order> candidates = new List<Order>();
        private readonly List<Func<Row>> receipts = new List<Func<Row>>();
        public Orders(IWorksites sites) { this.sites = sites; }

        public bool Observe(Row observation, int? focus, IWirePlan wire, bool allow)
        {
            var tasks = new List<Row>();
            foreach (var read in receipts) tasks.Add(read());
            observation["tasks"] = tasks;
            candidates.Clear();
            var actions = new List<Row>();
            var bedClearance = new List<int>();
            bool certain = !tasks.Exists(task => (string)task["status"] == "unknown");
            bool available = allow && certain && receipts.Count < 128;
            if (wire != null)
            {
                observation["wire"] = wire.Evidence;
                if (available && !wireSubmitted && tasks.TrueForAll(t => (string)t["status"] == "completed") &&
                    (string)wire.Evidence["reason"] == "disconnected")
                {
                    var order = new Order(wire);
                    candidates.Add(order);
                    actions.Add(order.Describe("planned"));
                }
            }
            else if (available)
            {
                foreach (var order in sites.Suggest(focus))
                {
                    if (sites.Check(order) != null) continue;
                    candidates.Add(order);
                    actions.Add(order.Describe("planned"));
                    if (order.Kind == "dig" && sites.CanClearForBed(order.Cell))
                        bedClearance.Add(order.Cell);
                    if (actions.Count == 24) break;
                }
            }
            observation["actions"] = actions;
            if (bedClearance.Count > 0) observation["bed_clearance"] = bedClearance;
            return certain;
        }

        public string Submit(Dictionary<string, string> command, int sequence, out Row task)
        {
            task = null;
            int cell;
            if (!int.TryParse(command["cell"], out cell)) return "invalid_cell";
            int end = -1;
            if (command["op"] == "connect_wire" && !int.TryParse(command["end_cell"], out end))
                return "invalid_span";
            Order order = candidates.Find(o => o.Cell == cell && o.Kind == command["op"] &&
                (o.Kind == "dig" || (o.Material == command["material"] &&
                (o.Wire != null ? o.Wire.Last == end : o.Building == command["building"]))));
            if (order == null) return "not_candidate";
            candidates.Clear();
            string denied = order.Wire != null ? order.Wire.Check() : sites.Check(order);
            if (denied != null) return denied;
            if (command.ContainsKey("purpose") && !sites.CanClearForBed(order.Cell))
                return "unsafe_clearance";
            if (order.Wire != null) wireSubmitted = true;
            Func<Row> read = order.Wire != null ? order.Wire.Submit() : sites.Submit(order);
            if (read == null) return "uncertain";
            task = order.Describe("accepted");
            task["task_id"] = sequence;
            Row receipt = task, final = null;
            receipts.Add(delegate {
                if (final != null) return final;
                var result = new Row(receipt);
                foreach (var pair in read()) result[pair.Key] = pair.Value;
                string status = (string)result["status"];
                if (status == "completed" || status == "unknown") final = result;
                return result;
            });
            return "ok";
        }
    }
}
