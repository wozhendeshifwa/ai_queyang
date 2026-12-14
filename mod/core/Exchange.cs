using System;
using System.IO;
using System.Text;
using System.Text.RegularExpressions;
using Newtonsoft.Json;

namespace OniBridge
{
    // One writer per direction. The caller creates a private, empty directory.
    public sealed class Exchange
    {
        private readonly string root;
        private readonly Session session;

        private static bool Identifier(string text)
        {
            return text != null && Regex.IsMatch(text, @"\A[a-f0-9]{32}\z");
        }

        private static Exchange Refuse(Action<string> report, string reason)
        {
            report(reason);
            return null;
        }

        // Only fixed stage codes cross this boundary. Never report args, paths or exceptions.
        public static Exchange Open(IWorld world, Action<string> report)
        {
            string token = Environment.GetEnvironmentVariable("ONI_AI_SESSION");
            string lineage = Environment.GetEnvironmentVariable("ONI_AI_LINEAGE");
            // Steam may launch another process without the parent's environment.
            // Never combine two channels or accept a repeated argument.
            if (Environment.GetEnvironmentVariable("ONI_LAB_SESSION") != null ||
                Environment.GetEnvironmentVariable("ONI_LAB_COPY") != null) return Refuse(report, "lab_conflict");
            string[] argv = BridgeArguments.Read();
            bool environment = token != null || lineage != null;
            for (int i = 1; i < argv.Length; ++i)
            {
                if (argv[i] == "-oniLabSession") return Refuse(report, "lab_conflict");
                bool sessionArg = argv[i] == "-oniAiSession";
                if (!sessionArg && argv[i] != "-oniAiLineage") continue;
                if (environment) return Refuse(report, "identity_conflict");
                if (++i == argv.Length || !Identifier(argv[i])) return Refuse(report, "argument_invalid");
                if (sessionArg)
                {
                    if (token != null) return Refuse(report, "session_duplicate");
                    token = argv[i];
                }
                else
                {
                    if (lineage != null) return Refuse(report, "lineage_duplicate");
                    lineage = argv[i];
                }
            }
            if (!Identifier(token)) return Refuse(report, "session_invalid_or_missing");
            if (!Identifier(lineage)) return Refuse(report, "lineage_invalid_or_missing");
            report(environment ? "identity_environment" : "identity_arguments");
            string root = Path.Combine(Path.GetTempPath(), "oni-ai-" + token);
            if (!PrivateDirectory(root, report)) return null;
            if (Directory.GetFileSystemEntries(root).Length != 0)
                return Refuse(report, "channel_not_empty");
            report("channel_empty");
            var exchange = new Exchange(root, new Session(token, lineage, world));
            using (File.Open(Path.Combine(root, "ready"), FileMode.CreateNew)) { }
            report("channel_ready");
            return exchange;
        }

        private Exchange(string path, Session state) { root = path; session = state; }

        private static bool PrivateDirectory(string path, Action<string> report = null)
        {
            if (path.StartsWith(@"\\", StringComparison.Ordinal))
            {
                if (report != null) report("channel_unc");
                return false;
            }
            var drive = new DriveInfo(Path.GetPathRoot(path)).DriveType;
            if (report != null) report("drive_" + drive.ToString().ToLowerInvariant());
            if (drive != DriveType.Fixed) return false;
            for (var dir = new DirectoryInfo(path); dir != null; dir = dir.Parent)
            {
                if (!dir.Exists)
                {
                    if (report != null) report("channel_missing");
                    return false;
                }
                if ((dir.Attributes & FileAttributes.ReparsePoint) != 0)
                {
                    if (report != null) report("channel_reparse");
                    return false;
                }
            }
            return true;
        }

        // Must run in the game thread. No game object escapes to another thread.
        public void Frame(long milliseconds)
        {
            if (File.Exists(Path.Combine(root, "takeover")) || !File.Exists(Path.Combine(root, "ready")))
                session.Takeover();
            session.Check(milliseconds);
            string request = Path.Combine(root, "request.json");
            if (!File.Exists(request)) return;
            if (!PrivateDirectory(root) ||
                (File.GetAttributes(request) & FileAttributes.ReparsePoint) != 0)
                throw new IOException("invalid_channel");
            string reply = Path.Combine(root, "reply.json");
            string pending = Path.Combine(root, "writing");
            if (File.Exists(reply)) throw new IOException("reply_pending");
            string body;
            using (var stream = File.Open(request, FileMode.Open, FileAccess.Read, FileShare.None))
            {
                if (stream.Length > 2048) body = "";
                else using (var reader = new StreamReader(stream, new UTF8Encoding(false, true), false))
                    body = reader.ReadToEnd();
            }
            File.Delete(request);
            using (var output = File.Open(pending, FileMode.CreateNew, FileAccess.Write, FileShare.None))
            using (var writer = new StreamWriter(output, new UTF8Encoding(false)))
                JsonSerializer.Create().Serialize(writer, session.Handle(body, milliseconds));
            File.Move(pending, reply);
        }
    }
}
