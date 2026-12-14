using System;
using System.Collections.Generic;
using System.Globalization;
using Row = System.Collections.Generic.Dictionary<string, object>;

namespace OniBridge
{
    public interface IWorld : IWorksites
    {
        string WorldId { get; }
        string Source { get; }
        long Tick { get; }
        bool Current { get; }
        bool Emergency { get; }
        bool Paused { get; }
        long PauseChanges { get; }
        void Pause();
        void Resume();
        Row Observe();
        int CellCount { get; }
        Row Inspect(int cell);
        Row Target(int cell);
    }

    public sealed class Session
    {
        private readonly string token, lineage, worldId;
        private readonly IWorld world;
        private readonly Orders orders;
        private readonly GasWindow gas = new GasWindow();
        private int sequence;
        private long lastTick, observedTick, observedAt;
        private bool armed, stopped, ownsPause, changed;
        private long heartbeat, pauseChangesAtHello;

        public Session(string token, string lineage, IWorld world)
        {
            this.token = token;
            this.lineage = lineage;
            this.world = world;
            orders = new Orders(world);
            worldId = world.WorldId;
        }

        private Row Reply(string reason)
        {
            return new Row {
                { "ok", reason == "ok" }, { "reason", reason }, { "seq", sequence },
                { "source", world.Source }, { "session", token }, { "world_id", worldId }, { "tick", lastTick },
                { "status", stopped ? "stopped" : armed ? "armed" : "idle" }
            };
        }

        public void Takeover() { stopped = true; }

        public void Check(long milliseconds)
        {
            if (changed) return;
            if (!world.Current || world.WorldId != worldId || world.Tick < lastTick)
                changed = stopped = true;
            else if (sequence != 0 && (milliseconds - heartbeat >= 10000 ||
                     world.PauseChanges != pauseChangesAtHello || (armed && world.Paused != ownsPause)))
                stopped = true;
        }

        public Row Handle(string text, long milliseconds)
        {
            if (changed) return Reply("world_changed");
            var command = Request.Parse(text);
            if (command == null) return Reply("invalid_request");
            if (command["session"] != token) return Reply("wrong_session");
            if (long.Parse(command["seq"], CultureInfo.InvariantCulture) != sequence + 1L) return Reply("out_of_order");
            string op = command["op"];
            if (sequence == 0 && op != "hello") return Reply("hello_required");
            if (sequence > 0)
            {
                if (op == "hello") return Reply("already_open");
                if (command["world_id"] != world.WorldId) return Reply("wrong_world");
                if (long.Parse(command["tick"], CultureInfo.InvariantCulture) != lastTick)
                    return Reply("stale_tick");
            }
            // Loading dialogs may pause and resume before the controller connects.
            // A current pause still blocks arm. Explicit takeover is always final.
            if (sequence == 0) pauseChangesAtHello = world.PauseChanges;
            ++sequence;
            lastTick = world.Tick;
            if (op == "hello" || op == "observe")
            {
                int? focus = null;
                if (command.ContainsKey("cell"))
                {
                    int cell;
                    if (!int.TryParse(command["cell"], out cell) || cell >= world.CellCount)
                        return Reply("invalid_cell");
                    focus = cell;
                }
                IWirePlan wire = null;
                if (command.ContainsKey("end_cell"))
                {
                    int end;
                    var wires = world as IWireSites;
                    if (wires == null || !int.TryParse(command["end_cell"], out end) ||
                        end >= world.CellCount || end <= focus.Value || end - focus.Value >= 6)
                        return Reply("invalid_span");
                    wire = wires.Survey(focus.Value, end);
                    focus = null;
                }
                Row target = focus.HasValue ? world.Target(focus.Value) : null;
                if (focus.HasValue && target == null) return Reply("invalid_cell");
                observedTick = lastTick;
                heartbeat = observedAt = milliseconds;
                Row obs = world.Observe();
                obs["source"] = world.Source;
                obs["lineage"] = lineage;
                gas.Sample(lastTick, target, obs);
                obs["paused"] = world.Paused;
                obs["world_id"] = world.WorldId;
                obs["tick"] = world.Tick;
                if (!orders.Observe(obs, focus, wire, !stopped && !world.Emergency)) stopped = true;
                obs["takeover"] = stopped;
                Row result = Reply("ok");
                result["observation"] = obs;
                return result;
            }
            if (op == "map")
            {
                int cursor;
                if (!int.TryParse(command["cursor"], out cursor) || cursor >= world.CellCount)
                    return Reply("invalid_cursor");
                var cells = new List<Row>();
                int end = cursor + Math.Min(1024, world.CellCount - cursor);
                for (; cursor < end; ++cursor)
                {
                    Row cell = world.Inspect(cursor);
                    if (cell != null) cells.Add(cell);
                }
                var result = Reply("ok");
                result["cells"] = cells;
                result["next_cursor"] = end < world.CellCount ? (int?)end : null;
                heartbeat = milliseconds;
                return result;
            }
            if (op == "takeover")
            {
                stopped = true;
                return Reply("ok");
            }
            if (stopped) return Reply("stopped");
            if (lastTick - observedTick > 25 || milliseconds - observedAt > 5000)
                return Reply("stale_observation");
            if (op == "arm")
            {
                if (armed || world.Paused || world.PauseChanges != pauseChangesAtHello) return Reply("not_available");
                armed = true;
                return Reply("ok");
            }
            if (!armed) return Reply("not_armed");
            if (op == "pause" && !world.Paused)
            {
                world.Pause();
                ownsPause = world.Paused;
                return Reply(ownsPause ? "ok" : "pause_failed");
            }
            bool submit = op == "dig" || op == "build" || op == "connect_wire";
            if ((op == "resume" || submit) && world.Emergency)
                return Reply("emergency");
            if (op == "resume" && ownsPause)
            {
                world.Resume();
                ownsPause = false;
                return Reply(!world.Paused ? "ok" : "resume_failed");
            }
            if (submit)
            {
                Row task;
                string outcome = orders.Submit(command, sequence, out task);
                if (outcome == "uncertain") stopped = true;
                var result = Reply(outcome);
                if (task != null)
                {
                    result["task_id"] = sequence;
                    result["task"] = task;
                }
                return result;
            }
            return Reply("not_allowed");
        }
    }
}
