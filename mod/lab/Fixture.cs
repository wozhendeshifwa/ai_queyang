using System;
using System.IO;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Threading;
using Row = System.Collections.Generic.Dictionary<string, object>;

// Same embedding harness as the ordinary bridge, running without managed Main.
internal static class Controlled
{
    public static void Run() { new OniBridge.Fixture("").Run(); }
}

namespace OniBridge
{
    internal sealed class Fixture : ITrialWorld
    {
        private readonly string fault;
        private bool applied;
        public Fixture(string test) { fault = test; Tick = 100; }
        public string LocalSave { get { return null; } }
        public string Source { get { return "controlled"; } }
        public string WorldId { get; private set; }
        public long Tick { get; private set; }
        public bool Paused { get; private set; }
        public void Pause() { Paused = true; }
        public void Resume()
        {
            if (fault == "reading_lease")
            {
                string lease = Path.Combine(Path.GetTempPath(), "oni-lab-" + Trial.Token, "lease");
                using (File.OpenRead(lease))
                {
                    DateTime initial = File.GetLastWriteTimeUtc(lease);
                    for (int i = 0; i < 300 && File.GetLastWriteTimeUtc(lease) == initial; ++i)
                        Thread.Sleep(10);
                    if (File.GetLastWriteTimeUtc(lease) <= initial) return;
                }
            }
            Paused = false;
        }
        public bool Safe(Setup plan) { return fault != "intervention" || Tick < 120; }
        public string Origin(Setup plan)
        {
            if (!plan.Sandbox && Trial.Copy != null)
            {
                // Match the real WorldGen.CanLoad -> File.Open(path, FileMode.Open).
                try
                {
                    using (var file = File.Open(Trial.Copy, FileMode.Open))
                        if (!file.CanRead || file.Length == 0) return null;
                }
                catch (IOException) { return null; }
            }
            if (fault == "wrong_origin") return new String('0', 64);
            return plan.Survey ? "16a0eeb0791b6c92451fd284dd9f599e0a7dbe7f6ebea6e2d2d06c7f74aec112" : plan.Start;
        }
        public Row Survey(Setup plan)
        {
            return new Row {
                { "version", "766861+" }, { "sites", new Row[] { new Row {
                    { "site", new Row { { "gas_cell", 25 }, { "barrier_cell", 15 }, { "lower_cell", 5 } } }
                } } }
            };
        }
        public Row State(Setup plan)
        {
            return new Row {
                { "version", "766861+" }, { "initial", Inspect(plan.Gas) },
                { "supply", new Row {
                    { "cell", plan.Build }, { "powered", fault != "unwired_site" },
                    { "additional_w", 120 }, { "safe_w", fault == "overload" ? 200 : 1000 },
                    { "stored_j", fault == "empty_battery" ? 0 : 2000 },
                    { "generated_w", 0 }, { "load_w", 120 }
                } },
                { "offset", fault == "unequal" && plan.Variant ? 1 : 0 },
                { "context", new Row { { "passage", "closed" }, { "lower_co2", fault == "wrong_conditions" ? "high" : "low" } } }
            };
        }
        public Row Inspect(int cell)
        {
            if (fault == "missing" && Tick > 150) return null;
            return new Row { { "cell", cell }, { "gas", true }, { "mass_kg", 1.25 },
                { "element", applied && Tick >= 160 ? "Oxygen" : "CarbonDioxide" } };
        }
        public void Apply(Setup plan) { applied = true; }
        public Row DiffuserOutput(Setup plan)
        {
            return new Row {
                { "cell", plan.Build }, { "output_cell", plan.Gas }, { "connected", fault != "unwired" },
                { "powered", fault != "unpowered" && !(fault == "lost_power" && Tick == 400) },
                { "active", fault != "idle" }, { "oxygen_kg_s", fault == "zero_rate" ? 0.0 : 0.5 }
            };
        }
        public string Readback(Setup plan) { return fault == "unfinished" ? "accepted" : "completed"; }

        public static int Main(string[] args)
        {
            var json = Assembly.Load(File.ReadAllBytes(Path.Combine(args[0], "Newtonsoft.Json.dll")));
            AppDomain.CurrentDomain.AssemblyResolve += (sender, e) =>
                new AssemblyName(e.Name).Name == "Newtonsoft.Json" ? json : null;
            return new Fixture(args[1]).Run();
        }

        [MethodImpl(MethodImplOptions.NoInlining)]
        internal int Run()
        {
            if (fault.StartsWith("menu_"))
            {
                if (fault == "menu_ordinary") return Startup.CanResume ? 0 : 1;
                if (fault == "menu_invalid") return Startup.CanResume ? 2 : 0;
                var path = Path.Combine(Path.GetTempPath(), "oni-lab-" + Trial.Token);
                bool early = Startup.CanResume;
                if (Startup.TakeFolder() != null) return 3;
                if (fault == "menu_takeover") File.WriteAllText(Path.Combine(path, "takeover"), "");
                File.WriteAllText(Path.Combine(path, "pid"),
                    System.Diagnostics.Process.GetCurrentProcess().Id.ToString());
                string got = Startup.TakeFolder();
                if (got != (fault == "menu_takeover" ? null : path)) return 4;
                if (early || Startup.CanResume) return 5;
                return Startup.TakeFolder() == null ? 0 : 6;
            }
            WorldId = fault == "same_world" ? new String('1', 32) : Guid.NewGuid().ToString("N");
            if (Trial.Token == null) return 2;
            for (int i = 0; i < 200 && Trial.AuthorizedFolder() == null; ++i) Thread.Sleep(10);
            var trial = Trial.Open(this);
            if (trial == null || fault == "disconnect") return 2;
            while (!trial.Finished)
            {
                trial.Frame();
                if (Paused) Thread.Sleep(10);
                else Tick += fault == "tick_gap" ? 2 : 1;
            }
            string folder = Path.Combine(Path.GetTempPath(), "oni-lab-" +
                Trial.Token);
            for (int i = 0; i < 1000; ++i, Thread.Sleep(10))
                if (File.Exists(Path.Combine(folder, "takeover")))
                    return fault == "abnormal_exit" ? 3 : 0;
            return 4;
        }
    }
}
