using System;
using System.IO;
using System.Collections.Generic;
using System.Reflection;
using System.Runtime.CompilerServices;
using OniBridge;
using Row = System.Collections.Generic.Dictionary<string, object>;

internal sealed class Controlled : IWorld, IWireSites
{
    private bool co2;
    public bool Emergency { get; private set; }
    public string Source { get { return "controlled"; } }
    public string WorldId { get { return "test-world"; } }
    private long tick = 100;
    public long Tick { get { return tick; } }
    private bool loaded = true;
    public bool Current { get { return loaded; } }
    public bool Paused { get; private set; }
    public long PauseChanges { get; private set; }
    public void Pause() { Paused = true; }
    public void Resume() { Paused = false; }
    private readonly HashSet<int> occupied = new HashSet<int>();
    private bool supplied = true, completed, removed, locked, inaccessible, uncertain;

    private int wireFirst = -1, wireLast = -1;
    private bool network, power;
    private string wireEvent;

    public IWirePlan Survey(int first, int last)
    {
        return new WirePlan(first, last, ReadWire, () => wireEvent == "wire_tool_busy" ? wireEvent : null,
            delegate {
                wireFirst = first;
                wireLast = last;
                return !uncertain;
            }, () => Tick);
    }

    private WirePart ReadWire(int cell)
    {
        bool joined = wireFirst <= cell && cell <= wireLast;
        string probe = cell == 26 ? wireEvent : null;
        var device = cell == 24 ? "ManualGenerator" : cell == 26 ? "Battery" :
                     cell == 27 ? "MineralDeoxidizer" : null;
        int circuit = joined && network ? 1 : cell;
        return new WirePart {
            X = cell % 32, Y = cell / 32, Identity = probe == "wire_replaced" ? 700 : cell,
            Material = probe == "wire_other" ? "IronOre" : "Cuprite", Circuit = circuit,
            Fault = probe == "wire_gap" ? "missing_wire" : probe == "wire_fog" ? "hidden_wire" :
                    probe == "wire_locked" ? "locked" : probe == "wire_inaccessible" ? "unreachable" : null,
            Branch = probe == "wire_branch", Left = joined && cell > wireFirst,
            Right = joined && cell < wireLast || probe == "wire_partial",
            Device = device == null ? null : new Row {
                { "building", device }, { "power_cell", cell }, { "circuit", circuit },
                { "powered", power }, { "watts_used", power ? 120 : 0 },
                { "operational", power }, { "active", power }
            }
        };
    }

    public IEnumerable<Order> Suggest(int? focus)
    {
        foreach (var order in new[] {
            new Order(8, "Bed", "SandStone"), new Order(12),
            new Order(16, "MineralDeoxidizer", "Cuprite"),
            new Order(20, "GasPermeableMembrane", "Cuprite")
        })
            if (!focus.HasValue || focus.Value == order.Cell) yield return order;
    }

    private string terrain, digFrame;
    public bool CanClearForBed(int cell)
    {
        if (cell != 12 || terrain == null) return false;
        return BedClearance.Fits(delegate(int x, int y) {
            if ((terrain == "unknown" && x == -1 && y == 1) ||
                (terrain == "liquid_above" && x == 0 && y == 1) ||
                (terrain == "wet_side" && x == 1 && y == 0)) return BedCell.Unsafe;
            if (terrain == "support_above" && x == 0 && y == 1) return BedCell.Ground;
            if (y == -1) return terrain == "missing_floor" ? BedCell.Oxygen : BedCell.Ground;
            if (x == 0 && y == 0) return BedCell.Sandstone;
            return BedCell.Oxygen;
        });
    }

    public string Check(Order order)
    {
        if (occupied.Contains(order.Cell)) return "occupied";
        if (inaccessible) return "unreachable";
        if (locked && order.Building == "GasPermeableMembrane") return "locked";
        return supplied || order.Kind == "dig" ? null : "short_material";
    }

    public Func<Row> Submit(Order order)
    {
        occupied.Add(order.Cell);
        if (uncertain) return null;
        var dig = new DigReadback();
        return delegate {
            if (removed) return new Row { { "status", "unknown" }, { "reason", "removed" } };
            if (order.Kind == "dig")
            {
                var transition = dig.Observe(tick, !completed && digFrame != "dig_cancelled",
                    digFrame != "dig_replaced", digFrame != "dig_finishing",
                    completed || digFrame == "dig_finishing");
                if (transition != null) return transition;
                if (digFrame == "dig_near")
                    return new Row { { "status", "accepted" }, { "reason", "marked" },
                                     { "progress", 0.9821414 } };
            }
            if (completed) return new Row { { "status", "completed" }, { "reason", "observed" } };
            if (inaccessible || (!supplied && order.Kind == "build"))
                return new Row { { "status", "blocked" },
                    { "reason", inaccessible ? "unreachable" : "short_material" } };
            return new Row { { "status", "accepted" }, { "reason", "queued" } };
        };
    }

    public int CellCount { get { return 1025; } }

    public Row Inspect(int cell)
    {
        if (cell != 8 && cell != 10 && cell != 12 && cell != 16 && cell != 20 && cell != 1024)
            return null;
        bool solid = cell == 12 && !completed && digFrame != "dig_finishing";
        return new Row {
            { "cell", cell }, { "visible", cell == 10 ? 0 : 255 },
            { "world_index", cell == 1024 ? 1 : 0 }, { "x", cell % 32 }, { "y", cell / 32 },
            { "element", solid ? (terrain == null ? "Dirt" : "SandStone") : co2 ? "CarbonDioxide" : "Oxygen" }, { "mass_kg", solid ? 500 : 1.5 },
            { "solid", solid }, { "foundation", false }, { "gas", !solid }, { "temperature_k", 295.25 }
        };
    }

    public Row Target(int cell) { return cell == 1024 ? null : Inspect(cell); }

    public Row Observe()
    {
        return new Row {
            { "version", "controlled-1" }, { "cycle", 1 },
            { "active_world", 0 }, { "cell_count", CellCount }, { "emergency", Emergency },
            { "metrics", new Row {
                { "oxygen_g", 1500 }, { "algae_kg", supplied ? 100 : 0 }, { "dupes", 1 },
                { "beds", completed && occupied.Contains(8) ? 1 : 0 }, { "power_ok", true },
                { "food_kcal", 5000 }
            } },
            { "context", new Row { { "lower_co2", "unknown" }, { "passage", "unknown" } } },
            { "duplicants", new[] { new Row { { "id", 1 }, { "cell", 8 } } } },
            { "buildings", new Row[0] },
            { "resources_kg", new Row { { "Algae", supplied ? 100 : 0 },
                { "SandStone", supplied ? 200 : 0 }, { "Cuprite", supplied ? 500 : 0 } } }
        };
    }

    public static void Main(string[] args)
    {
        var json = Assembly.Load(File.ReadAllBytes(Path.Combine(args[0], "Newtonsoft.Json.dll")));
        AppDomain.CurrentDomain.AssemblyResolve += (sender, e) =>
            new AssemblyName(e.Name).Name == "Newtonsoft.Json" ? json : null;
        Run();
    }

    [MethodImpl(MethodImplOptions.NoInlining)]
    private static void Run()
    {
        var world = new Controlled();
        var exchange = Exchange.Open(world, code => Console.Error.WriteLine("[OniBridge] " + code));
        if (exchange == null) { Environment.ExitCode = 1; return; }
        Console.WriteLine("ready");
        long now = 0;
        string input;
        while ((input = Console.ReadLine()) != null)
        {
            if (input == "player_pause")
            {
                ++world.PauseChanges;
                world.Pause();
            }
            if (input == "player_resume")
            {
                ++world.PauseChanges;
                world.Resume();
            }
            if (input == "advance_one_tick") world.tick += 1;
            if (input == "advance_far") world.tick += 30;
            if (input == "disconnect") now += 10000;
            if (input == "reload" || input == "sandbox") world.loaded = false;
            if (input == "co2") world.co2 = true;
            if (input == "emergency") world.Emergency = true;
            if (input == "lost_resources") world.supplied = false;
            if (input == "bed_gap" || input == "liquid_above" || input == "support_above" ||
                input == "missing_floor" || input == "wet_side" || input == "unknown")
                world.terrain = input;
            if (input == "dig_near" || input == "dig_finishing" || input == "dig_cancelled" ||
                input == "dig_replaced") world.digFrame = input;
            if (input.StartsWith("wire_")) world.wireEvent = input;
            if (input == "wire_producing") world.power = world.network = true;
            if (input == "wire_network") world.network = true;
            if (input == "wire_power") world.power = true;
            if (input == "completed") world.completed = true;
            if (input == "removed") world.removed = true;
            if (input == "locked") world.locked = true;
            if (input == "unreachable") world.inaccessible = true;
            if (input == "uncertain") world.uncertain = true;
            exchange.Frame(now);
            Console.WriteLine("done");
        }
    }
}
