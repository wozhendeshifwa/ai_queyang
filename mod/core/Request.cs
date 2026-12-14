using System.Collections.Generic;
using System.Text.RegularExpressions;

namespace OniBridge
{
    // Deliberately small JSON subset: bounded ASCII ids and nonnegative integers only.
    // Reject duplicate keys, type coercion, comments, nesting and unrequested parameters.
    internal static class Request
    {
        private const string Space = @"[ \r\n\t]*";
        private const string Pair = "\"(?<key>[a-z_]{1,16})\"" + Space + ":" + Space +
            "(?<value>\"[A-Za-z0-9._-]{1,96}\"|0|[1-9][0-9]{0,14})";
        private static readonly Regex Format = new Regex(@"\A" + Space + @"\{" + Space +
            Pair + "(?:" + Space + "," + Space + Pair + ")*" + Space + @"\}" + Space + @"\z");

        public static Dictionary<string, string> Parse(string input)
        {
            var match = Format.Match(input);
            if (!match.Success) return null;
            var keys = match.Groups["key"].Captures;
            var values = match.Groups["value"].Captures;
            var fields = new Dictionary<string, string>();
            for (int i = 0; i < keys.Count; ++i)
            {
                string key = keys[i].Value, value = values[i].Value;
                bool number = key == "seq" || key == "tick" || key == "cursor" || key == "cell" || key == "end_cell";
                if (fields.ContainsKey(key) || number == (value[0] == '"')) return null;
                fields.Add(key, value.Trim('"'));
            }
            if (!fields.ContainsKey("op") || !fields.ContainsKey("session") ||
                !fields.ContainsKey("seq")) return null;
            if (fields["op"] == "hello") return fields.Count == 3 ? fields : null;
            if (!fields.ContainsKey("world_id") || !fields.ContainsKey("tick")) return null;
            if (fields["op"] == "connect_wire")
                return fields.Count == 8 && fields.ContainsKey("cell") && fields.ContainsKey("end_cell") &&
                    fields.ContainsKey("material") ? fields : null;
            if (fields["op"] == "observe" && fields.ContainsKey("end_cell"))
                return fields.Count == 7 && fields.ContainsKey("cell") ? fields : null;
            if (fields["op"] == "dig" && fields.ContainsKey("purpose"))
                return fields.Count == 7 && fields.ContainsKey("cell") && fields["purpose"] == "bed"
                    ? fields : null;
            if (fields["op"] == "dig" || (fields["op"] == "observe" && fields.Count > 5))
                return fields.Count == 6 && fields.ContainsKey("cell") ? fields : null;
            if (fields["op"] == "build")
                return fields.Count == 8 && fields.ContainsKey("cell") &&
                    fields.ContainsKey("building") && fields.ContainsKey("material") ? fields : null;
            if (fields["op"] == "map")
                return fields.Count == 6 && fields.ContainsKey("cursor") ? fields : null;
            return fields.Count == 5 ? fields : null;
        }
    }
}
