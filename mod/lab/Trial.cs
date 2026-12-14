using System;
using System.IO;
using System.Diagnostics;
using System.Text;
using System.Text.RegularExpressions;
using Newtonsoft.Json;
using Row = System.Collections.Generic.Dictionary<string, object>;

namespace OniBridge
{
    internal static class Startup
    {
        private static bool tried;
        private static readonly Stopwatch waiting = Stopwatch.StartNew();
        internal static bool CanResume { get { return !Trial.LabLaunch; } }
        internal static string TakeFolder()
        {
            if (tried || Trial.Token == null) return null;
            var root = Path.Combine(Path.GetTempPath(), "oni-lab-" + Trial.Token);
            if (waiting.ElapsedMilliseconds > 180000 || File.Exists(Path.Combine(root, "takeover")))
            {
                tried = true;
                return null;
            }
            // The host atomically publishes pid only after Steam's child has been verified.
            if (!File.Exists(Path.Combine(root, "pid"))) return null;
            tried = true;
            return Trial.AuthorizedFolder();
        }
    }

    // No arbitrary actions or paths. The only two variants are fixed by the protocol.
    internal sealed class Setup
    {
        public readonly string Session, Digest, Start, Arm, Mode, Material;
        public readonly int Gas, Barrier, Lower, Build;
        public readonly bool Survey;
        public readonly long? StartTick;
        public bool Sandbox { get { return Mode == "sandbox"; } }
        public bool Variant { get { return Arm == "variant"; } }

        public Setup(string token, string text, string source)
        {
            string[] f = text.Split(' ');
            Survey = f.Length == 12 && f[11] == "survey";
            if (!Survey && f.Length == 12)
            {
                if (f[3] != "sandbox" || !Regex.IsMatch(f[11], @"\A[0-9]{1,15}\z")) throw new InvalidDataException();
                StartTick = long.Parse(f[11]);
            }
            if ((f.Length != 11 && f.Length != 12) || f[0] != token || f[10] != source ||
                !Regex.IsMatch(f[1], @"\A[0-9a-f]{64}\z") ||
                !Regex.IsMatch(f[4], @"\A[0-9a-f]{64}\z") ||
                !Regex.IsMatch(f[9], @"\A[a-zA-Z0-9_-]{1,64}\z") ||
                (f[2] != "control" && f[2] != "variant") ||
                (f[3] != "sandbox" && f[3] != "branch"))
                throw new InvalidDataException();
            Session = token; Digest = f[1]; Arm = f[2]; Mode = f[3]; Start = f[4];
            Gas = int.Parse(f[5]); Barrier = int.Parse(f[6]); Lower = int.Parse(f[7]);
            Build = int.Parse(f[8]); Material = f[9];
            if (Lower < 0 || Barrier <= Lower || Build < 0 ||
                (Sandbox ? Build != 0 || Material != "none" || Gas - Barrier != Barrier - Lower :
                    !Survey && (Math.Abs(Gas - Barrier) != 1 || Gas - Build != Barrier - Lower ||
                                Build == Gas || Build == Barrier || Build == Lower)))
                throw new InvalidDataException();
        }
    }

    internal interface ITrialWorld
    {
        string Source { get; }
        string LocalSave { get; }
        string WorldId { get; }
        long Tick { get; }
        bool Paused { get; }
        void Pause();
        void Resume();
        bool Safe(Setup plan);
        string Origin(Setup plan);
        Row State(Setup plan);
        Row Survey(Setup plan);
        Row Inspect(int cell);
        void Apply(Setup plan);
        string Readback(Setup plan);
        Row DiffuserOutput(Setup plan);
    }

    internal sealed class Trial
    {
        private readonly string folder;
        private readonly ITrialWorld world;
        private readonly Setup plan;
        private Row identity;
        private readonly Stopwatch clock = Stopwatch.StartNew();
        private long start;
        private long previous, co2;
        private string last;
        private bool running;
        public bool Finished { get; private set; }
        public bool Acknowledged { get { return Finished && File.Exists(FileAt("ack")); } }

        private string FileAt(string name) { return Path.Combine(folder, name); }

        internal static bool Local(string path)
        {
            if (path.StartsWith(@"\\", StringComparison.Ordinal) ||
                new DriveInfo(Path.GetPathRoot(path)).DriveType != DriveType.Fixed) return false;
            for (var dir = new DirectoryInfo(path); dir != null; dir = dir.Parent)
                if (!dir.Exists || (dir.Attributes & FileAttributes.ReparsePoint) != 0) return false;
            return true;
        }

        private string Read(string name)
        {
            string path = FileAt(name);
            if ((File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0 ||
                new FileInfo(path).Length > 512) throw new IOException();
            using (var stream = File.Open(path, FileMode.Open, FileAccess.Read, FileShare.Read | FileShare.Delete))
            using (var reader = new StreamReader(stream, Encoding.ASCII))
                return reader.ReadToEnd();
        }

        private void Publish(string name, Row data)
        {
            string path = FileAt(name + ".writing");
            using (var file = File.Open(path, FileMode.CreateNew, FileAccess.Write, FileShare.None))
            using (var writer = new StreamWriter(file, new UTF8Encoding(false)))
                JsonSerializer.Create().Serialize(writer, data);
            File.Move(path, FileAt(name + ".json"));
        }

        private static string ParseSession()
        {
            string token = Environment.GetEnvironmentVariable("ONI_LAB_SESSION");
            string[] args;
            try { args = BridgeArguments.Read(); }
            catch (Exception) { LabLaunch = true; return null; }
            LabLaunch = token != null || Environment.GetEnvironmentVariable("ONI_LAB_COPY") != null ||
                Array.IndexOf(args, "-oniLabSession") >= 0;
            if (!String.IsNullOrEmpty(Environment.GetEnvironmentVariable("ONI_AI_SESSION")) ||
                !String.IsNullOrEmpty(Environment.GetEnvironmentVariable("ONI_AI_LINEAGE"))) return null;
            for (int i = 1; i < args.Length; ++i)
            {
                if (args[i] == "-oniAiSession" || args[i] == "-oniAiLineage") return null;
                if (args[i] != "-oniLabSession") continue;
                if (!String.IsNullOrEmpty(token) || ++i >= args.Length) return null;
                token = args[i];
            }
            return token != null && Regex.IsMatch(token, @"\A[a-f0-9]{32}\z") ? token : null;
        }

        internal static bool LabLaunch { get; private set; }
        internal static readonly string Token = ParseSession();
        internal static string Copy { get; private set; }

        public static string AuthorizedFolder()
        {
            string token = Token;
            if (token == null) return null;
            string root = Path.Combine(Path.GetTempPath(), "oni-lab-" + token);
            string pid = Path.Combine(root, "pid"), plan = Path.Combine(root, "plan");
            if (!Local(root) || Directory.GetFileSystemEntries(root).Length != 2 ||
                !File.Exists(plan) || !File.Exists(pid) || new FileInfo(pid).Length > 2048 ||
                (File.GetAttributes(plan) & FileAttributes.ReparsePoint) != 0 ||
                (File.GetAttributes(pid) & FileAttributes.ReparsePoint) != 0) return null;
            string[] binding = File.ReadAllLines(pid, Encoding.UTF8);
            if (binding.Length < 1 || binding.Length > 2 ||
                binding[0] != Process.GetCurrentProcess().Id.ToString()) return null;
            Copy = binding.Length == 2 ? binding[1] : null;
            string env = Environment.GetEnvironmentVariable("ONI_LAB_COPY");
            if (!String.IsNullOrEmpty(env) && Copy != env) return null;
            return root;
        }

        public static Trial Open(ITrialWorld world)
        {
            var root = AuthorizedFolder();
            return root == null ? null : new Trial(root, Token, world);
        }

        private Trial(string root, string token, ITrialWorld scene)
        {
            folder = root;
            world = scene;
            plan = new Setup(token, Read("plan"), world.Source);
            if (!plan.StartTick.HasValue) Begin();
        }

        private void Begin()
        {
            clock.Restart();
            if (world.Paused || !world.Safe(plan)) { Stop("unsafe_world"); return; }
            string origin = world.Origin(plan);
            if (!plan.Survey && origin != plan.Start) { Stop("origin_mismatch"); return; }
            var state = plan.Survey ? world.Survey(plan) : world.State(plan);
            if (state == null) { Stop("invalid_site"); return; }
            identity = new Row {
                { "source", world.Source }, { "session", plan.Session }, { "plan_hash", plan.Digest },
                { "arm", plan.Arm }, { "mode", plan.Mode }, { "start_hash", origin },
                { "pid", Process.GetCurrentProcess().Id }, { "world_id", world.WorldId },
                { "module", typeof(Trial).Module.ModuleVersionId.ToString("N") },
                { "version", state["version"] }
            };
            var ready = new Row(identity) { { "state", state }, { "tick", world.Tick } };
            if (world.LocalSave != null) ready["save"] = world.LocalSave;
            start = previous = world.Tick;
            if (plan.Survey)
            {
                Publish("ready", ready);
                Finished = true;
                return;
            }
            world.Pause();
            if (!world.Paused) { Stop("cannot_pause"); return; }
            Publish("ready", ready);
        }

        public void Stop(string reason)
        {
            if (Finished) return;
            Finished = true;
            var error = identity == null ? new Row() : new Row(identity);
            error["reason"] = reason;
            Publish("error", error);
        }

        public void Frame()
        {
            if (Finished) return;
            if (!Local(folder) || File.Exists(FileAt("takeover")) || !world.Safe(plan))
            { Stop("takeover_or_isolation_lost"); return; }
            if (identity == null)
            {
                if (world.Tick > plan.StartTick.Value) Stop("missed_start");
                else if (world.Tick == plan.StartTick.Value) Begin();
                else if (clock.ElapsedMilliseconds > 900000) Stop("timeout");
                return;
            }
            string lease = FileAt("lease");
            if (!File.Exists(lease))
            {
                if (running || clock.ElapsedMilliseconds > 10000) Stop("disconnected");
                return;
            }
            double age = (System.DateTime.UtcNow - File.GetLastWriteTimeUtc(lease)).TotalSeconds;
            if (age < -1 || age > 4 || Read("lease") != world.WorldId ||
                clock.ElapsedMilliseconds > 190000)
            { Stop("lease_expired"); return; }
            long now = world.Tick;
            if (!running)
            {
                if (now != start || !world.Paused) { Stop("start_changed"); return; }
                if (plan.Variant) world.Apply(plan);
                running = true;
                world.Resume();
            }
            if (world.Paused || now < previous || now - previous > 1)
            { Stop("incomplete_window"); return; }
            Row gas = world.Inspect(plan.Gas);
            if (gas == null || (!(bool)gas["gas"] && (string)gas["element"] != "Vacuum")
                || !gas.ContainsKey("mass_kg")) { Stop("missing_metric"); return; }
            if (now > previous && last == "CarbonDioxide") ++co2;
            previous = now;
            last = (string)gas["element"];
            string task = plan.Variant ? world.Readback(plan) : "untouched";
            if (task == "unknown" || task == "blocked") { Stop("unfinished"); return; }
            if (now - start != 300) return;
            if (plan.Variant && task != "completed") { Stop("unfinished"); return; }
            var result = new Row(identity) {
                { "tick", now }, { "samples", now - start }, { "task", task },
                { "co2_ticks", co2 }, { "gas", gas },
                { "oxygen_g", last == "Oxygen" ? 1000 * Convert.ToDouble(gas["mass_kg"]) : 0 }
            };
            if (!plan.Sandbox && plan.Variant)
            {
                var output = world.DiffuserOutput(plan);
                if (output == null || (int)output["cell"] != plan.Build ||
                    (int)output["output_cell"] != plan.Gas) { Stop("diffuser_missing"); return; }
                if (!(bool)output["connected"]) { Stop("diffuser_disconnected"); return; }
                if (!(bool)output["powered"]) { Stop("diffuser_unpowered"); return; }
                if (!(bool)output["active"]) { Stop("diffuser_idle"); return; }
                double rate = Convert.ToDouble(output["oxygen_kg_s"]);
                if (!(rate > 0) || Double.IsInfinity(rate)) { Stop("no_oxygen_output"); return; }
                result["production"] = output;
            }
            world.Pause();
            Publish("result", result);
            Finished = true;
        }
    }
}
