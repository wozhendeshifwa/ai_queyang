using System;
using System.Diagnostics;
using HarmonyLib;

namespace OniBridge
{
    public sealed class LocalMod : KMod.UserMod2
    {
        public override void OnLoad(Harmony harmony)
        {
            Report("on_load");
            base.OnLoad(harmony);
            Report("loaded");
        }

        internal static void Report(string code) { UnityEngine.Debug.Log("[OniBridge] " + code); }
    }

    [HarmonyPatch(typeof(Game), "Update")]
    internal static class Driver
    {
        private static readonly Stopwatch Clock = Stopwatch.StartNew();
        private static bool finished;
        private static string lastStage;
        private static Exchange exchange;
        internal static NativeWorld World;

        private static void Postfix()
        {
            if (finished) return;
            try
            {
                if (exchange == null)
                {
                    if (lastStage == null) LocalMod.Report("first_frame");
                    string stage = NativeWorld.Readiness();
                    if (lastStage != stage) LocalMod.Report(stage);
                    lastStage = stage;
                    if (stage != "world_ready") return;
                    World = new NativeWorld();
                    exchange = Exchange.Open(World, LocalMod.Report);
                    if (exchange == null) { finished = true; World = null; return; }
                }
                exchange.Frame(Clock.ElapsedMilliseconds);
            }
            catch (Exception)
            {
                // In particular, never replay a command after an uncertain game or I/O result.
                finished = true;
                World = null;
                exchange = null;
                LocalMod.Report("stopped_exception");
            }
        }
    }

    [HarmonyPatch(typeof(Game), "SetIsLoading")]
    internal static class Loading
    {
        private static void Prefix() { if (Driver.World != null) Driver.World.Invalidate(); }
    }

    [HarmonyPatch(typeof(Game), "OnCleanUp")]
    internal static class Cleanup
    {
        private static void Prefix() { if (Driver.World != null) Driver.World.Invalidate(); }
    }

    [HarmonyPatch(typeof(SpeedControlScreen), "Pause")]
    internal static class PauseRequested
    {
        private static void Prefix() { if (Driver.World != null) Driver.World.OnPauseChange(); }
    }

    [HarmonyPatch(typeof(SpeedControlScreen), "Unpause")]
    internal static class ResumeRequested
    {
        private static void Prefix() { if (Driver.World != null) Driver.World.OnPauseChange(); }
    }
}
