using System;
using Row = System.Collections.Generic.Dictionary<string, object>;

namespace OniBridge
{
    // One sample per 200 ms simulation tick. Holds the previous reading over that
    // interval. A missed tick or a change of target starts a new measurement.
    internal sealed class GasWindow
    {
        private int cell = -1;
        private long start, previous, co2Ticks;
        private bool co2;

        public void Sample(long tick, Row target, Row observation)
        {
            if (target == null) { cell = -1; return; }
            observation["target"] = target;
            var metrics = (Row)observation["metrics"];
            var context = (Row)observation["context"];
            foreach (var key in new[] { "passage", "lower_co2" })
                if (target.ContainsKey(key)) context[key] = target[key];
            int current = (int)target["cell"];
            string element = (string)target["element"];
            metrics.Remove("oxygen_g");
            if (!(bool)target["gas"] && element != "Vacuum") { cell = -1; return; }
            if (target.ContainsKey("mass_kg"))
                metrics["oxygen_g"] = element == "Oxygen" ? 1000 * Convert.ToDouble(target["mass_kg"]) : 0;
            if (cell != current || tick - previous > 1)
            {
                cell = current;
                start = tick;
                co2Ticks = 0;
            }
            else if (tick != previous && co2) ++co2Ticks;
            previous = tick;
            co2 = element == "CarbonDioxide";
            if (tick == start) return;
            metrics["co2_fraction"] = (double)co2Ticks / (tick - start);
            metrics["co2_window_ticks"] = tick - start;
        }
    }
}
