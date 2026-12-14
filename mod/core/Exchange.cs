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

        public static Exchange Open(IWorld world)
        {
            string token = Environment.GetEnvironmentVariable("ONI_AI_SESSION");
            string lineage = Environment.GetEnvironmentVariable("ONI_AI_LINEAGE");
            // Steam may launch another process without the parent's environment.
            // Never combine two channels or accept a repeated argument.
            if (Environment.GetEnvironmentVariable("ONI_LAB_SESSION") != null ||
                Environment.GetEnvironmentVariable("ONI_LAB_COPY") != null) return null;
            string[] argv = Environment.GetCommandLineArgs();
            bool environment = token != null || lineage != null;
            for (int i = 1; i < argv.Length; ++i)
            {
                if (argv[i] == "-oniLabSession") return null;
                bool sessionArg = argv[i] == "-oniAiSession";
                if (!sessionArg && argv[i] != "-oniAiLineage") continue;
                if (environment || ++i == argv.Length || !Identifier(argv[i])) return null;
                if (sessionArg)
                {
                    if (token != null) return null;
                    token = argv[i];
                }
                else
                {
                    if (lineage != null) return null;
                    lineage = argv[i];
                }
            }
            if (!Identifier(token) || !Identifier(lineage)) return null;
            string root = Path.Combine(Path.GetTempPath(), "oni-ai-" + token);
            if (!PrivateDirectory(root) || Directory.GetFileSystemEntries(root).Length != 0)
                return null;
            var exchange = new Exchange(root, new Session(token, lineage, world));
            using (File.Open(Path.Combine(root, "ready"), FileMode.CreateNew)) { }
            return exchange;
        }

        private Exchange(string path, Session state) { root = path; session = state; }

        private static bool PrivateDirectory(string path)
        {
            if (path.StartsWith(@"\\", StringComparison.Ordinal) ||
                new DriveInfo(Path.GetPathRoot(path)).DriveType != DriveType.Fixed)
                return false;
            for (var dir = new DirectoryInfo(path); dir != null; dir = dir.Parent)
                if (!dir.Exists || (dir.Attributes & FileAttributes.ReparsePoint) != 0) return false;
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
