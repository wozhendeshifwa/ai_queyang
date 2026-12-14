using System;
using System.Collections.Generic;
using Row = System.Collections.Generic.Dictionary<string, object>;

namespace OniBridge
{
    internal sealed class WirePart
    {
        public int X, Y, Identity;
        public string Fault;
        public bool Branch;
        public string Material;
        public int? Circuit;
        public bool Left, Right;
        public Row Device;
    }

    internal sealed class WirePlan : IWirePlan
    {
        public int First { get; private set; }
        public int Last { get; private set; }
        public string Material { get; private set; }
        public Row Evidence { get; private set; }
        private readonly Dictionary<int, int> identities = new Dictionary<int, int>();
        private readonly Func<int, WirePart> read;
        private readonly Func<string> availability;
        private readonly Func<bool> apply;
        private readonly Func<long> tick;

        public WirePlan(int first, int last, Func<int, WirePart> read, Func<string> availability,
                        Func<bool> apply, Func<long> tick)
        {
            First = first;
            Last = last;
            this.read = read;
            this.availability = availability;
            this.apply = apply;
            this.tick = tick;
            Evidence = Inspect();
        }

        private Row Inspect()
        {
            var segments = new List<Row>();
            bool linked = true, same = true, anyLink = false, outside = false;
            string fault = null;
            var circuits = new HashSet<int>();
            bool repeated = false;
            WirePart previous = null;
            for (int cell = First; cell <= Last; ++cell)
            {
                WirePart part = read(cell);
                if (Material == null) Material = part.Material;
                if (!identities.ContainsKey(cell)) identities.Add(cell, part.Identity);
                if (fault == null)
                {
                    if (part.Fault != null) fault = part.Fault;
                    else if (part.Material == null || part.Material != Material) fault = "mixed_material";
                    else if (identities[cell] != part.Identity) fault = "changed_wire";
                    else if (previous != null && (part.Y != previous.Y || part.X != previous.X + 1))
                        fault = "not_horizontal";
                }
                if (part.Circuit.HasValue && !circuits.Add(part.Circuit.Value)) repeated = true;
                outside |= part.Branch || (cell == First && part.Left) || (cell == Last && part.Right);
                anyLink |= part.Left || part.Right;
                segments.Add(new Row {
                    { "cell", cell }, { "x", part.X }, { "y", part.Y },
                    { "material", part.Material }, { "left", part.Left }, { "right", part.Right },
                    { "branch", part.Branch }, { "fault", part.Fault },
                    { "circuit", part.Circuit }, { "device", part.Device }
                });
                if (previous != null)
                {
                    linked &= previous.Right && part.Left;
                    same &= previous.Circuit.HasValue && previous.Circuit == part.Circuit;
                }
                previous = part;
            }
            return new Row {
                { "cell", First }, { "end_cell", Last }, { "segments", segments },
                { "linked", linked }, { "same_circuit", same },
                { "reason", fault ?? (outside ? "outside_link" :
                    linked ? (same ? "connected" : "split_circuit") :
                    anyLink || repeated ? "partial_link" : availability() ?? "disconnected") }
            };
        }

        public string Check()
        {
            string reason = (string)Inspect()["reason"];
            return reason == "disconnected" ? null : reason;
        }

        public Func<Row> Submit()
        {
            long started = tick();
            if (!apply()) return null;
            return delegate {
                var now = Inspect();
                string reason = (string)now["reason"];
                bool waiting = reason == "split_circuit" && tick() - started < 25;
                return new Row {
                    { "status", reason == "connected" ? "completed" : waiting ? "accepted" : "unknown" },
                    { "reason", reason }
                };
            };
        }
    }
}
