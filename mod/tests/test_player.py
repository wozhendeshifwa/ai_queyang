"""Player CLI against the C# file exchange in a separate process. No game launch."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest


REPO = Path(__file__).resolve().parents[2]
PYTHON_MODULE = [sys.executable, "-B", "-X", "utf8", "-m"]
CLI = [*PYTHON_MODULE, "oni_ai.player"]


class PlayerTests(unittest.TestCase):
    def setUp(self):
        setup = subprocess.run([*CLI, "prepare"], cwd=REPO, capture_output=True)
        self.assertEqual(setup.returncode, 0, setup.stderr)
        ids = json.loads(setup.stdout)
        self.session = ids["session"]
        self.args = ["--session", self.session, "--lineage", ids["lineage"], "--source", "controlled"]
        self.root = Path(tempfile.gettempdir()) / ("oni-ai-" + self.session)
        self.addCleanup(shutil.rmtree, self.root)
        self.host = subprocess.Popen(
            [options.harness, options.managed], text=True, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, env={**os.environ, "ONI_AI_SESSION": self.session,
                                         "ONI_AI_LINEAGE": ids["lineage"]})
        self.addCleanup(self.close)
        self.assertEqual(self.host.stdout.readline().strip(), "ready")
        self.requests = []

    def close(self):
        self.host.stdin.close()
        self.host.wait(timeout=5)
        self.host.stdout.close()

    def frame(self, event="frame"):
        self.host.stdin.write(event + "\n")
        self.host.stdin.flush()
        self.assertEqual(self.host.stdout.readline().strip(), "done")

    def invoke(self, op="run", *args, code=0, intercept=None):
        session = self.args[:2] if op in ("takeover", "status") else self.args
        extra = ["--steps", "1"] if op == "run" else []
        command = [*PYTHON_MODULE, "oni_ai.wire"] if op == "wire" else [*CLI, op]
        # The protocol driver pumps frames in this thread. Wire surveys can
        # exceed the Windows pipe buffer before the child exits.
        with tempfile.TemporaryFile() as output, subprocess.Popen(
                [*command, *session, *extra, *args], cwd=REPO,
                stdout=output, stderr=subprocess.PIPE) as player:
            deadline = time.monotonic() + 10
            packet = self.root / "request.json"
            while player.poll() is None:
                if time.monotonic() > deadline:
                    player.kill()
                    self.fail("player did not return")
                if packet.exists():
                    try:
                        request = json.loads(packet.read_bytes())
                    except PermissionError:
                        time.sleep(0.01)
                        continue
                    self.requests.append(request["op"])
                    event = intercept(player, request) if intercept else None
                    if event is True:
                        break
                    self.frame(event or "frame")
                time.sleep(0.005)
            _, err = player.communicate(timeout=5)
            output.seek(0)
            out = output.read()
            self.assertEqual(player.returncode, code, (out, err))
            if options.show:
                sys.stdout.buffer.write(out)
            return [json.loads(line) for line in out.splitlines()]

    def test_wire_default_reads_only_then_one_command_checks_network_and_device(self):
        span = ("--cell", "24", "--end-cell", "29")
        view, = self.invoke("wire", *span)
        self.assertEqual(view["wire"]["reason"], "disconnected")
        self.assertNotIn("arm", self.requests)

        def step(player, request):
            if "connect_wire" in self.requests and request["op"] == "observe":
                reads = self.requests[self.requests.index("connect_wire"):].count("observe")
                return "wire_network" if reads == 1 else "wire_power"

        results = self.invoke("wire", *span, "--connect", "Cuprite", intercept=step)
        self.assertEqual([x["event"] for x in results], ["survey", "accepted", "connected", "powered"])
        self.assertEqual(results[-1]["budget"]["actions_left"], 0)
        self.assertEqual(results[-1]["load"]["watts_used"], 120)
        self.assertEqual(self.requests.count("connect_wire"), 1)
        self.invoke("wire", *span, "--connect", "Cuprite")
        self.assertEqual(self.requests.count("connect_wire"), 1)

    def test_interrupted_wire_recovers_only_the_pending_order_and_checks_power(self):
        span = ("--cell", "24", "--end-cell", "29", "--connect", "Cuprite")
        def stop_after_send(player, request):
            if request["op"] == "connect_wire":
                player.kill()
                self.frame()
                return True

        self.invoke("wire", *span, code=1, intercept=stop_after_send)
        self.frame("wire_network")
        self.frame("wire_power")
        reports = self.invoke("wire", *span)
        self.assertEqual(reports[-1]["event"], "powered")
        self.assertEqual(reports[-1]["budget"]["actions_left"], 0)
        self.assertEqual(self.requests.count("connect_wire"), 1)

    def test_wire_exhausted_budget_cannot_be_replenished_by_another_command(self):
        self.invoke("run", "--actions", "0")
        reports = self.invoke("wire", "--cell", "24", "--end-cell", "29", "--connect", "Cuprite", code=1)
        self.assertEqual(reports[-1]["reason"], "no_order_permit")
        self.assertNotIn("connect_wire", self.requests)

    def test_wire_mismatch_and_missing_power_evidence_never_submit(self):
        reports = self.invoke("wire", "--cell", "24", "--end-cell", "26",
                              "--connect", "Cuprite", code=1)
        self.assertFalse(reports[0]["ports_present"])
        self.assertNotIn("connect_wire", self.requests)

    def test_wire_same_circuit_without_draw_reports_no_power_on_timeout(self):
        def connected_only(player, request):
            if "connect_wire" in self.requests and request["op"] == "observe":
                return "wire_network"

        reports = self.invoke("wire", "--cell", "24", "--end-cell", "29", "--connect", "Cuprite",
                              "--seconds", "1", code=1, intercept=connected_only)
        self.assertEqual(reports[-1]["reason"], "power_unconfirmed")
        self.assertTrue(reports[-2]["wire"]["same_circuit"])
        self.assertFalse(reports[-2]["load"]["powered"])
        self.assertEqual(self.requests.count("connect_wire"), 1)

    def test_wire_power_already_available_at_first_read_still_records_connection(self):
        def both(player, request):
            if "connect_wire" in self.requests and request["op"] == "observe":
                return "wire_producing"

        reports = self.invoke("wire", "--cell", "24", "--end-cell", "29", "--connect", "Cuprite",
                              intercept=both)
        self.assertEqual([r["event"] for r in reports], ["survey", "accepted", "connected", "powered"])

    def test_killed_sender_recovers_receipt_then_observes_without_reissuing(self):
        def interrupt(player, request):
            if request["op"] == "build":
                player.kill()
                self.frame()
                return True

        self.invoke(code=1, intercept=interrupt)
        self.assertEqual(self.requests[-1], "build")
        working, = self.invoke("run", "--actions", "8")
        self.assertEqual(self.requests[-1], "observe")
        self.assertEqual(working["event"], "working")
        self.assertEqual(working["budget"]["actions_left"], 0)
        self.assertEqual(self.requests.count("build"), 1)

    def test_elapsed_simulation_time_survives_restart_despite_larger_budget(self):
        self.frame("lost_resources")
        wait, = self.invoke("run", "--seconds", "5")
        self.assertEqual(wait["event"], "wait")
        self.frame("advance_far")
        exhausted, = self.invoke("run", "--seconds", "120", "--steps", "3")
        self.assertEqual(exhausted["event"], "budget_exhausted")
        self.assertEqual(exhausted["budget"]["ticks_left"], 0)
        self.assertNotIn("arm", self.requests)

    def test_blockage_distinguishes_stock_from_route_and_keeps_original_blueprint(self):
        self.invoke("run", "--actions", "5")
        self.frame("lost_resources")
        supply, = self.invoke()
        self.assertEqual(supply["event"], "await_material")
        self.frame("unreachable")
        route, = self.invoke()
        self.assertEqual(route["event"], "check_route")
        self.assertNotEqual(route["next"], supply["next"])
        self.assertEqual(self.requests.count("build"), 1)
        self.frame("completed")
        done, = self.invoke()
        self.assertEqual(done["event"], "completed")

    def test_stall_uses_simulated_ticks_and_stops_poll_loop(self):
        self.invoke("run", "--stall-ticks", "25")
        self.frame("advance_far")
        stalled, = self.invoke("run", "--steps", "2")
        self.assertEqual(stalled["event"], "stalled")
        self.assertEqual(stalled["task"]["status"], "accepted")
        self.assertEqual(self.requests.count("build"), 1)

    def test_map_covers_fog_then_dig_only_a_legal_target_with_no_usable_bed_material(self):
        self.frame("lost_resources")
        result, = self.invoke("run", "--map", "--dig-target", "12")
        self.assertEqual(result["map"]["loaded"], 6)
        self.assertEqual(result["map"]["fog"], 1)
        self.assertEqual(result["map"]["pages"], 2)
        self.assertEqual(result["task"]["kind"], "dig")
        self.assertEqual(result["task"]["cell"], 12)
        self.frame("completed")
        done, = self.invoke()
        self.assertEqual(done["event"], "completed")

    def test_only_a_verified_own_pause_can_be_released_after_restart(self):
        denied, = self.invoke("resume")
        self.assertEqual(denied["event"], "resume_denied")
        paused, = self.invoke("pause")
        self.assertEqual(paused["event"], "paused")
        resumed, = self.invoke("resume")
        self.assertEqual(resumed["event"], "resumed")
        self.frame("emergency")
        paused, = self.invoke()
        self.assertEqual(paused["event"], "paused")
        denied, = self.invoke("resume")
        self.assertEqual(denied["event"], "resume_denied")
        self.frame("player_pause")
        self.invoke("resume", code=1)
        self.assertEqual(self.requests.count("resume"), 1)
        self.assertNotIn("build", self.requests)

    def test_takeover_during_run_blocks_issuance_and_preserves_prior_evidence(self):
        def intervene(player, request):
            if request["op"] == "arm":
                takeover = subprocess.run([*CLI, "takeover", "--session", self.session],
                                          cwd=REPO, capture_output=True, timeout=5)
                self.assertEqual(takeover.returncode, 0)
                self.assertEqual(json.loads(takeover.stdout)["event"], "takeover_requested")

        self.invoke(code=1, intercept=intervene)
        self.invoke(code=1)
        snapshot, = self.invoke("status")
        self.assertTrue(snapshot["takeover"])
        self.assertNotIn("build", self.requests)

    def test_missing_construction_evidence_stops_even_if_the_site_later_changes(self):
        self.invoke("run", "--actions", "2")
        self.frame("removed")
        stopped, = self.invoke(code=1)
        self.assertEqual(stopped["reason"], "unknown_task:removed")
        self.frame("completed")
        self.invoke(code=1)
        self.assertEqual(self.requests.count("build"), 1)

    def test_reload_before_placement_invalidates_the_session(self):
        self.invoke("map")
        self.frame("reload")
        stopped, = self.invoke(code=1)
        self.assertEqual(stopped["reason"], "world_changed")
        self.assertNotIn("build", self.requests)

    def test_an_unknown_submission_is_never_sent_again_and_can_be_inspected(self):
        self.frame("uncertain")
        stopped, = self.invoke(code=1)
        self.assertEqual(stopped["reason"], "uncertain")
        self.invoke("run", "--actions", "4", code=1)
        self.assertEqual(self.requests.count("build"), 1)
        report, = self.invoke("status")
        self.assertEqual(report["pending"], "build")
        self.assertEqual(report["stop_reason"], "uncertain")
        self.assertTrue(report["takeover"])

    def test_timeout_stops_before_delayed_construction_and_cannot_be_rearmed(self):
        def lose_frame(player, request):
            if request["op"] == "build":
                player.wait(timeout=4)
                self.frame()
                return True

        stopped, = self.invoke("run", "--timeout", "1.5", code=1, intercept=lose_frame)
        self.assertEqual(stopped["reason"], "timeout")
        status, = self.invoke("status")
        self.assertTrue(status["takeover"])
        self.assertEqual(status["pending"], "build")
        self.invoke(code=1)
        self.assertEqual(self.requests.count("build"), 1)

    def test_heartbeat_disconnect_stops_during_the_next_observation(self):
        self.invoke("map")
        self.frame("disconnect")
        stopped, = self.invoke(code=1)
        self.assertEqual(stopped["reason"], "session_stopped")
        self.assertNotIn("arm", self.requests)

    def test_initial_human_pause_has_no_release_permit(self):
        self.frame("player_pause")
        paused, = self.invoke()
        self.assertEqual(paused["event"], "player_pause")
        denied, = self.invoke("resume")
        self.assertEqual(denied["event"], "resume_denied")
        self.assertEqual(self.requests, ["hello", "observe"])

    def test_zero_order_budget_survives_restart(self):
        first, = self.invoke("run", "--actions", "0")
        second, = self.invoke("run", "--actions", "4")
        self.assertEqual(first["event"], "budget_exhausted")
        self.assertEqual(second["budget"]["actions_left"], 0)
        self.assertNotIn("build", self.requests)

    def test_controlled_data_cannot_claim_game_identity(self):
        self.args[-1] = "game"
        stopped, = self.invoke(code=1)
        self.assertEqual(stopped["reason"], "invalid_receipt")
        self.assertEqual(self.requests, ["hello"])

    def test_map_only_evidence_can_be_read_without_waking_or_arming_the_host(self):
        result, = self.invoke("map")
        checked, = self.invoke("status")
        self.assertEqual(checked["map"]["sha256"], result["map"]["sha256"])
        self.assertEqual(checked["world_id"], "test-world")
        self.assertEqual(self.requests, ["hello", "map", "map"])

    def test_fresh_target_scan_cannot_renew_expired_colony_plan(self):
        def elapsed(player, request):
            if request["op"] == "observe" and "cell" in request:
                return "advance_far"

        stopped, = self.invoke(code=1, intercept=elapsed)
        self.assertEqual(stopped["reason"], "stale_colony_observation")
        self.assertNotIn("build", self.requests)

    def test_mismatched_handshake_cannot_be_reported_as_game_evidence(self):
        self.args[-1] = "game"
        self.invoke(code=1)
        report, = self.invoke("status")
        self.assertNotIn("source", report)
        self.assertTrue(report["takeover"])

    @unittest.skipUnless(sys.platform == "win32", "Windows 文件共享语义")
    def test_transient_exclusive_reply_lock_only_retries_the_read(self):
        import _winapi

        def busy(player, request):
            if request["op"] == "build":
                # Exclusive handle closes and removes the placeholder atomically.
                handle = _winapi.CreateFile(str(self.root / "reply.json"), 0x40000000, 0,
                                            0, 1, 0x04000000, 0)
                try:
                    time.sleep(0.15)
                finally:
                    _winapi.CloseHandle(handle)

        accepted, = self.invoke(intercept=busy)
        self.assertEqual(accepted["event"], "accepted")
        self.assertEqual(self.requests.count("build"), 1)

    def test_explicit_bed_extension_waits_for_a_verified_gap_and_respects_the_budget(self):
        self.frame("lost_resources")
        self.frame("bed_gap")
        waiting, = self.invoke()
        self.assertEqual(waiting["event"], "wait")
        self.frame("support_above")
        unsafe, = self.invoke("run", "--expand-bed")
        self.assertEqual(unsafe["event"], "wait")
        self.frame("bed_gap")
        accepted, = self.invoke("run", "--expand-bed")
        self.assertEqual(accepted["event"], "accepted")
        self.assertEqual(accepted["task"]["kind"], "dig")
        self.assertEqual(accepted["site"]["element"], "SandStone")
        self.assertEqual(accepted["budget"]["actions_left"], 0)
        self.assertIn("observation:bed_clearance", accepted["decision"]["sources"])
        self.assertEqual(self.requests.count("dig"), 1)

    def test_expansion_never_displaces_a_buildable_bed(self):
        self.frame("bed_gap")
        accepted, = self.invoke("run", "--expand-bed")
        self.assertEqual(accepted["task"]["building"], "Bed")
        self.assertNotIn("dig", self.requests)

    def test_dig_handoff_is_pending_across_controller_restarts(self):
        self.frame("lost_resources")
        accepted, = self.invoke("run", "--dig-target", "12")
        self.frame("dig_near")
        almost, = self.invoke()
        self.assertGreater(almost["task"]["progress"], 0.98)
        self.frame("dig_finishing")
        transition, = self.invoke()
        self.assertEqual(transition["event"], "working")
        self.assertEqual(transition["task"]["reason"], "await_mark_removal")
        self.frame("advance_one_tick")
        self.frame("completed")
        done, = self.invoke()
        self.assertEqual(done["event"], "completed")
        self.assertEqual(done["task"]["task_id"], accepted["task"]["task_id"])
        self.assertEqual(self.requests.count("dig"), 1)

    def test_legal_bed_then_new_controller_reads_completion_before_replanning(self):
        accepted, = self.invoke()
        self.assertEqual(accepted["event"], "accepted")
        self.assertEqual(accepted["source"], "controlled")
        self.assertEqual(accepted["decision"]["kind"], "act")
        task = accepted["task"]
        self.assertEqual((task["building"], task["cell"], task["material"]), ("Bed", 8, "SandStone"))
        self.assertIn("observe", self.requests)
        self.frame("completed")
        completed, = self.invoke()
        self.assertEqual(completed["event"], "completed")
        self.assertEqual(completed["task"]["task_id"], task["task_id"])
        self.assertEqual(self.requests.count("build"), 1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--managed", type=Path, required=True)
    parser.add_argument("--harness", type=Path, required=True)
    parser.add_argument("--show", action="store_true", help="保留每次控制器的 JSONL 输出")
    parser.add_argument("--loop", action="store_true", help="经统一学习入口运行全部普通控制器场景")
    options, cases = parser.parse_known_args()
    if options.loop:
        CLI = [*PYTHON_MODULE, "oni_ai.loop", "player"]
    unittest.main(argv=[__file__, *cases], verbosity=2)
