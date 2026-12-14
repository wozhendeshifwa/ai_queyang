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
        public string Kind { get { return Building == null ? "dig" : "build"; } }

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
            if (Building != null)
            {
                result["building"] = Building;
                result["material"] = Material;
                id += "-" + Building + "-" + Material;
            }
            result["id"] = id;
            return result;
        }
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
        private readonly List<Order> candidates = new List<Order>();
        private readonly List<Func<Row>> receipts = new List<Func<Row>>();
        public Orders(IWorksites sites) { this.sites = sites; }

        public bool Observe(Row observation, int? focus, bool allow)
        {
            var tasks = new List<Row>();
            foreach (var read in receipts) tasks.Add(read());
            observation["tasks"] = tasks;
            candidates.Clear();
            var actions = new List<Row>();
            var bedClearance = new List<int>();
            bool certain = !tasks.Exists(task => (string)task["status"] == "unknown");
            if (allow && certain && receipts.Count < 128)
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
            Order order = candidates.Find(o => o.Cell == cell && o.Kind == command["op"] &&
                (o.Kind == "dig" || (o.Building == command["building"] && o.Material == command["material"])));
            if (order == null) return "not_candidate";
            candidates.Clear();
            string denied = sites.Check(order);
            if (denied != null) return denied;
            if (command.ContainsKey("purpose") && !sites.CanClearForBed(order.Cell))
                return "unsafe_clearance";
            Func<Row> read = sites.Submit(order);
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
