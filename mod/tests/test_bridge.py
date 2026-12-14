"""Black-box checks against the same file exchange and protocol as the KMod."""

import argparse
import json
import os
from pathlib import Path
import secrets
import subprocess
import tempfile
import unittest

MOD = Path(__file__).resolve().parents[1]
CSC = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"


class BridgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if options.harness:
            cls.harness = options.harness.resolve(strict=True)
            return
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.harness = Path(temp.name) / "Controlled.exe"
        subprocess.run(
            [CSC, "/nologo", "/utf8output", "/warnaserror+", "/target:exe", f"/out:{cls.harness}",
             f"/reference:{managed / 'Newtonsoft.Json.dll'}",
             *sorted((MOD / "core").glob("*.cs")), MOD / "tests/Controlled.cs"],
            check=True
        )

    def setUp(self):
        self.session = secrets.token_hex(16)
        self.root = Path(tempfile.gettempdir()) / ("oni-ai-" + self.session)
        self.root.mkdir()
        self.process = subprocess.Popen(
            [self.harness, managed], text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            env={**os.environ, "ONI_AI_SESSION": self.session, "ONI_AI_LINEAGE": "b" * 32}
        )
        self.addCleanup(self.close)
        self.assertEqual(self.process.stdout.readline().strip(), "ready")

    def close(self):
        self.process.stdin.close()
        self.process.wait(timeout=5)
        self.process.stdout.close()
        for filename in ("request.json", "reply.json", "ready", "writing", "takeover"):
            (self.root / filename).unlink(missing_ok=True)
        self.root.rmdir()

    def frame(self, event="frame"):
        self.process.stdin.write(event + "\n")
        self.process.stdin.flush()
        self.assertEqual(self.process.stdout.readline().strip(), "done")

    def send(self, op, **args):
        request = {"session": self.session, "op": op}
        if op == "hello":
            request["seq"] = 1
        else:
            request.update(seq=self.last["seq"] + 1, tick=self.last["tick"],
                           world_id=self.last["world_id"])
        request.update(args)
        return self.raw(json.dumps(request))

    def raw(self, payload):
        tmp = self.root / "sending"
        tmp.write_text(payload, encoding="utf-8")
        tmp.rename(self.root / "request.json")
        self.frame()
        out = self.root / "reply.json"
        reply = json.loads(out.read_bytes())
        out.unlink()
        self.last = reply
        return reply

    def test_wire_six_adjacent_finished_segments_can_still_be_disconnected(self):
        self.send("hello")
        survey = self.send("observe", cell=24, end_cell=29)
        self.assertTrue(survey["ok"], survey["reason"])
        line = survey["observation"]["wire"]
        self.assertEqual([part["cell"] for part in line["segments"]], list(range(24, 30)))
        self.assertFalse(line["linked"])
        self.assertFalse(line["same_circuit"])
        self.assertEqual(line["reason"], "disconnected")
        self.assertEqual(survey["status"], "idle")

    def test_wire_acceptance_links_network_and_power_are_separate(self):
        self.send("hello")
        self.send("arm")
        span = dict(cell=24, end_cell=29)
        obs = self.send("observe", **span)["observation"]
        self.assertEqual([a["kind"] for a in obs["actions"]], ["connect_wire"])
        order = self.send("connect_wire", material="Cuprite", **span)
        self.assertEqual(order["task"]["status"], "accepted")
        obs = self.send("observe", **span)["observation"]
        self.assertTrue(obs["wire"]["linked"])
        self.assertFalse(obs["wire"]["same_circuit"])
        self.assertEqual(obs["tasks"][0]["status"], "accepted")
        self.frame("wire_network")
        obs = self.send("observe", **span)["observation"]
        self.assertTrue(obs["wire"]["same_circuit"])
        self.assertEqual(obs["tasks"][0]["status"], "completed")
        self.assertEqual(obs["tasks"][0]["task_id"], order["seq"])
        self.assertFalse(obs["wire"]["segments"][3]["device"]["powered"])
        self.frame("wire_power")
        obs = self.send("observe", **span)["observation"]
        self.assertTrue(obs["wire"]["segments"][3]["device"]["powered"])
        self.assertEqual(obs["wire"]["segments"][3]["device"]["watts_used"], 120)
        self.assertEqual(obs["actions"], [])

    def test_wire_recheck_rejects_breaks_other_material_hidden_and_changed_pieces(self):
        self.send("hello")
        self.send("arm")
        span = dict(cell=24, end_cell=29)
        for event, reason in [
                ("wire_gap", "missing_wire"), ("wire_other", "mixed_material"),
                ("wire_fog", "hidden_wire"), ("wire_partial", "partial_link"),
                ("wire_replaced", "changed_wire"), ("wire_branch", "outside_link"),
                ("wire_locked", "locked"), ("wire_inaccessible", "unreachable")]:
            with self.subTest(event=event):
                self.frame("wire_reset")
                self.assertEqual(len(self.send("observe", **span)["observation"]["actions"]), 1)
                self.frame(event)
                order = self.send("connect_wire", material="Cuprite", **span)
                self.assertEqual(order["reason"], reason)
                self.assertEqual(self.send("observe", **span)["observation"]["tasks"], [])
        for end in (24, 23, 30, 1025, 999999999999999):
            self.assertEqual(self.send("observe", cell=24, end_cell=end)["reason"], "invalid_span")
        self.assertEqual(self.send("observe", cell=31, end_cell=32)["observation"]["wire"]["reason"],
                         "not_horizontal")

    def test_wire_needs_control_current_survey_and_exact_material_and_end(self):
        self.send("hello")
        request = dict(cell=24, end_cell=29, material="Cuprite")
        self.assertEqual(self.send("connect_wire", **request)["reason"], "not_armed")
        self.send("arm")
        self.assertEqual(self.send("connect_wire", **request)["reason"], "not_candidate")
        self.send("observe", cell=24, end_cell=29)
        for wrong in (dict(end_cell=28), dict(material="IronOre"), dict(cell=25)):
            self.assertEqual(self.send("connect_wire", **(request | wrong))["reason"], "not_candidate")
        self.frame("advance_far")
        self.assertEqual(self.send("connect_wire", **request)["reason"], "stale_observation")
        self.send("observe", cell=24, end_cell=29)
        self.frame("emergency")
        self.assertEqual(self.send("connect_wire", **request)["reason"], "emergency")
        self.assertEqual(self.send("observe")["observation"]["tasks"], [])

    def test_wire_takeover_blocks_even_an_approved_candidate(self):
        self.send("hello")
        self.send("arm")
        self.send("observe", cell=24, end_cell=29)
        (self.root / "takeover").touch()
        refused = self.send("connect_wire", cell=24, end_cell=29, material="Cuprite")
        self.assertEqual(refused["reason"], "stopped")
        obs = self.send("observe", cell=24, end_cell=29)["observation"]
        self.assertEqual(obs["wire"]["reason"], "disconnected")
        self.assertEqual(obs["tasks"], [])

    def test_wire_network_timeout_stops_and_replay_does_not_repeat(self):
        self.send("hello")
        self.send("arm")
        span = dict(cell=24, end_cell=29)
        self.send("observe", **span)
        order = self.send("connect_wire", **span, material="Cuprite")
        self.assertEqual(self.send("connect_wire", **span, material="Cuprite", seq=order["seq"])["reason"],
                         "out_of_order")
        self.assertEqual(self.send("observe", **span)["observation"]["actions"], [])
        self.assertEqual(self.send("connect_wire", **span, material="Cuprite")["reason"], "not_candidate")
        self.frame("advance_far")
        view = self.send("observe", **span)
        self.assertEqual(view["status"], "stopped")
        self.assertEqual(len(view["observation"]["tasks"]), 1)
        self.assertEqual(view["observation"]["tasks"][0]["reason"], "split_circuit")

    def test_wire_uncertain_submission_always_requires_read_only_inspection(self):
        self.send("hello")
        self.send("arm")
        self.send("observe", cell=24, end_cell=29)
        self.frame("uncertain")
        outcome = self.send("connect_wire", cell=24, end_cell=29, material="Cuprite")
        self.assertEqual((outcome["reason"], outcome["status"]), ("uncertain", "stopped"))
        self.assertTrue(self.send("observe", cell=24, end_cell=29)["observation"]["wire"]["linked"])
        self.assertEqual(self.send("connect_wire", cell=24, end_cell=29, material="Cuprite")["reason"],
                         "stopped")

    def test_wire_invalidated_between_survey_and_order_keeps_prior_limits_and_explains_why(self):
        self.send("hello")
        self.send("arm")
        self.send("observe", cell=24, end_cell=29)
        self.frame("wire_tool_busy")
        result = self.send("connect_wire", cell=24, end_cell=29, material="Cuprite")
        self.assertEqual(result["reason"], "wire_tool_busy")
        self.assertEqual(self.send("observe", cell=24, end_cell=29)["observation"]["wire"]["reason"],
                         "wire_tool_busy")

    def test_explicit_session_observes_without_granting_control(self):
        hello = self.send("hello")
        self.assertTrue(hello["ok"])
        self.assertEqual(hello["observation"]["source"], "controlled")
        self.assertEqual(hello["session"], self.session)
        self.assertEqual(hello["status"], "idle")
        self.assertEqual(self.send("pause")["reason"], "not_armed")

    def test_handshake_reports_fixed_reasons_without_path_or_identifiers(self):
        with tempfile.TemporaryDirectory() as work:
            token = secrets.token_hex(16)
            env = {**os.environ, "TEMP": work, "TMP": work, "ONI_AI_SESSION": token,
                   "ONI_AI_LINEAGE": "b" * 32}
            root = Path(work) / ("oni-ai-" + token)
            for reason in ("channel_missing", "channel_not_empty", "channel_ready"):
                with self.subTest(reason=reason):
                    if reason == "channel_not_empty":
                        root.mkdir()
                        (root / "occupied").touch()
                    if reason == "channel_ready":
                        (root / "occupied").unlink()
                    result = subprocess.run([self.harness, managed], env=env, input="", text=True,
                                            capture_output=True, timeout=5)
                    self.assertEqual((root / "ready").is_file(), reason == "channel_ready")
                    self.assertIn("[OniBridge] " + reason, result.stderr)
                    self.assertIn("[OniBridge] drive_fixed", result.stderr)
                    self.assertNotIn(token, result.stderr)
                    self.assertNotIn("b" * 32, result.stderr)
                    self.assertNotIn(work, result.stderr)

    def test_launch_arguments_require_exactly_one_complete_identity(self):
        with tempfile.TemporaryDirectory() as work:
            env = {**os.environ, "TEMP": work, "TMP": work}
            env.pop("ONI_AI_SESSION", None)
            env.pop("ONI_AI_LINEAGE", None)
            token = secrets.token_hex(16)
            root = Path(work) / ("oni-ai-" + token)
            root.mkdir()
            args = ["-oniAiSession", token, "-oniAiLineage", "b" * 32]
            for extra, launch in [
                ({}, args[:2]), ({}, args + args[:2]),
                ({}, [*args, "-oniLabSession", "d" * 32]),
                ({"ONI_LAB_SESSION": "d" * 32}, args),
                ({"ONI_LAB_COPY": "copy"}, args),
                ({"ONI_AI_LINEAGE": "b" * 32}, args[:2]),
                ({"ONI_AI_SESSION": token, "ONI_AI_LINEAGE": "a" * 32}, args),
                ({"ONI_AI_SESSION": token, "ONI_AI_LINEAGE": "b" * 32}, args),
                ({}, [*args[:3], "invalid"]),
            ]:
                with self.subTest(extra=extra, launch=launch):
                    process = subprocess.run([self.harness, managed, *launch], env={**env, **extra},
                                             input="", capture_output=True, text=True, timeout=5)
                    self.assertNotEqual(process.returncode, 0)
                    self.assertFalse((root / "ready").exists())
            process = subprocess.run([self.harness, managed, "-unrelated", *args], env=env,
                                     input="", capture_output=True, text=True, timeout=5)
            self.assertEqual(process.returncode, 0, process.stderr)
            self.assertTrue((root / "ready").is_file())

    def test_only_pause_changes_after_hello_latch_takeover(self):
        self.frame("player_pause")
        self.frame("player_resume")
        self.assertEqual(self.send("hello")["status"], "idle")
        self.assertTrue(self.send("arm")["ok"])
        self.frame("player_pause")
        self.frame("player_resume")
        self.assertEqual(self.send("observe")["status"], "stopped")

    def test_initial_pause_still_blocks_control(self):
        self.frame("player_pause")
        self.assertTrue(self.send("hello")["observation"]["paused"])
        self.assertEqual(self.send("arm")["reason"], "not_available")
        self.frame("player_resume")
        self.assertEqual(self.send("arm")["status"], "stopped")

    def test_only_the_bridge_can_release_its_own_pause(self):
        self.send("hello")
        self.assertTrue(self.send("arm")["ok"])
        self.assertTrue(self.send("pause")["ok"])
        self.assertTrue(self.send("observe")["observation"]["paused"])
        self.assertTrue(self.send("resume")["ok"])
        self.frame("player_pause")
        self.assertFalse(self.send("resume")["ok"])
        self.assertTrue(self.send("observe")["observation"]["paused"])
        self.assertEqual(self.send("arm")["status"], "stopped")

    def test_action_permit_belongs_to_one_fresh_observation(self):
        greeting = self.send("hello")
        for invalid, reason in [
            ({"session": "a" * 32}, "wrong_session"),
            ({"seq": 1}, "out_of_order"),
            ({"seq": 5}, "out_of_order"),
            ({"world_id": "wrong"}, "wrong_world"),
            ({"tick": 99}, "stale_tick"),
            ({"extra": "invalid"}, "invalid_request"),
        ]:
            with self.subTest(invalid=invalid):
                self.assertEqual(self.send("arm", **invalid)["reason"], reason)
        self.frame("advance_one_tick")
        self.assertTrue(self.send("arm", tick=greeting["tick"])["ok"])
        self.frame("advance_far")
        self.assertEqual(self.send("pause")["reason"], "stale_observation")
        self.assertFalse(self.send("observe")["observation"]["paused"])
        self.assertTrue(self.send("pause")["ok"])
        self.assertEqual(self.send("pause", seq=self.last["seq"])["reason"], "out_of_order")

    def test_disconnect_is_terminal_and_never_resumes_simulation(self):
        self.send("hello")
        self.send("arm")
        self.send("pause")
        self.frame("disconnect")
        self.assertEqual(self.send("resume")["status"], "stopped")
        self.assertTrue(self.send("observe")["observation"]["paused"])
        self.assertFalse(self.send("arm")["ok"])

    def test_takeover_and_reload_are_terminal(self):
        self.send("hello")
        self.send("arm")
        self.assertEqual(self.send("takeover")["status"], "stopped")
        self.assertFalse(self.send("pause")["ok"])
        self.frame("reload")
        self.assertEqual(self.send("observe")["reason"], "world_changed")

    def test_paged_map_includes_fog_and_skips_unloaded_cells(self):
        self.send("hello")
        page = self.send("map", cursor=0)
        self.assertTrue(page["ok"])
        self.assertEqual(len(page["cells"]), 5)
        fog = page["cells"][1]
        self.assertEqual(fog["cell"], 10)
        self.assertEqual(fog["visible"], 0)
        self.assertEqual(fog["element"], "Oxygen")
        self.assertEqual(fog["mass_kg"], 1.5)
        self.assertEqual(fog["temperature_k"], 295.25)
        end = self.send("map", cursor=page["next_cursor"])
        self.assertEqual(end["cells"][0]["cell"], 1024)
        self.assertIsNone(end["next_cursor"])
        self.assertFalse(self.send("map", cursor=1025)["ok"])
    def test_blueprint_is_not_completion(self):
        hello = self.send("hello")
        bed = next(a for a in hello["observation"]["actions"] if a.get("building") == "Bed")
        self.assertEqual(bed["status"], "planned")
        self.send("arm")
        fields = dict(cell=bed["cell"], building="Bed", material="SandStone")
        order = self.send("build", **fields)
        self.assertTrue(order["ok"])
        self.assertEqual(order["task"]["status"], "accepted")
        self.assertFalse(self.send("build", **fields)["ok"])
        self.frame("lost_resources")
        status = self.send("observe")["observation"]["tasks"]
        self.assertEqual(len(status), 1)
        self.assertEqual(status[0]["status"], "blocked")
        self.assertEqual(status[0]["reason"], "short_material")
        self.frame("completed")
        completed = self.send("observe")["observation"]["tasks"][0]
        self.assertEqual(completed["status"], "completed")
        self.assertEqual(completed["task_id"], order["seq"])

    def test_only_fresh_known_reachable_ordinary_tasks(self):
        obs = self.send("hello")["observation"]
        self.assertEqual({a.get("building") for a in obs["actions"]},
                         {None, "Bed", "MineralDeoxidizer", "GasPermeableMembrane"})
        self.send("arm")
        for op, request in [
            ("sandbox", {}), ("load", {}), ("dig", {"cell": 999999}),
            ("build", dict(building="Bed", cell=8, material="Algae")),
            ("build", dict(building="Other", cell=8, material="SandStone")),
            ("build", dict(building="Bed", cell=10, material="SandStone")),
        ]:
            with self.subTest(op=op, request=request):
                self.assertFalse(self.send(op, **request)["ok"])
        self.frame("lost_resources")
        self.assertEqual(self.send("build", building="Bed", cell=8, material="SandStone")["reason"],
                         "short_material")
        self.assertEqual(self.send("observe")["observation"]["tasks"], [])

    def test_completed_tile_flag_may_clear_before_original_mark_is_destroyed(self):
        self.send("hello")
        self.send("arm")
        task = self.send("dig", cell=12)["task"]
        self.frame("dig_near")
        self.assertAlmostEqual(self.send("observe")["observation"]["tasks"][0]["progress"], 0.9821414)
        self.frame("dig_finishing")
        transient = self.send("observe")
        self.assertEqual(transient["status"], "armed")
        self.assertEqual(transient["observation"]["tasks"][0]["status"], "accepted")
        self.frame("advance_one_tick")
        self.frame("completed")
        result = self.send("observe")["observation"]["tasks"][0]
        self.assertEqual(result["task_id"], task["task_id"])
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["reason"], "tile_cleared")

    def test_finishing_dig_never_completes_from_a_stuck_mark(self):
        self.send("hello")
        self.send("arm")
        self.send("dig", cell=12)
        self.frame("dig_finishing")
        self.assertEqual(self.send("observe")["status"], "armed")
        self.frame("advance_far")
        final = self.send("observe")
        self.assertEqual(final["status"], "stopped")
        self.assertEqual(final["observation"]["tasks"][0]["reason"], "mark_not_retired")

    def test_replaced_dig_is_not_a_completion_transition(self):
        self.send("hello")
        self.send("arm")
        self.send("dig", cell=12)
        self.frame("dig_finishing")
        self.send("observe")
        self.frame("dig_replaced")
        result = self.send("observe")
        self.assertEqual(result["status"], "stopped")
        self.assertEqual(result["observation"]["tasks"][0]["reason"], "mark_changed")

    def test_high_progress_then_cancellation_never_counts_as_completion(self):
        self.send("hello")
        self.send("arm")
        self.send("dig", cell=12)
        self.frame("dig_near")
        self.send("observe")
        self.frame("dig_cancelled")
        result = self.send("observe")
        self.assertEqual(result["status"], "stopped")
        self.assertEqual(result["observation"]["tasks"][0]["reason"], "mark_lost")

    def test_dig_marker_disappearing_is_not_success(self):
        self.send("hello")
        self.send("arm")
        actions = self.send("observe", cell=12)["observation"]["actions"]
        self.assertEqual([a["kind"] for a in actions], ["dig"])
        self.assertTrue(self.send("dig", cell=12)["ok"])
        self.frame("removed")
        result = self.send("observe")
        self.assertEqual(result["observation"]["tasks"][0]["status"], "unknown")
        self.assertEqual(result["status"], "stopped")
        self.frame("completed")
        self.assertEqual(self.send("observe")["observation"]["tasks"][0]["status"], "unknown")

    def test_bed_extension_requires_dry_open_space_and_two_supported_floor_cells(self):
        self.frame("bed_gap")
        self.assertEqual(self.send("hello")["observation"].get("bed_clearance"), [12])
        self.send("arm")
        for hazard in ("liquid_above", "support_above", "missing_floor", "wet_side", "unknown"):
            with self.subTest(hazard=hazard):
                self.frame("bed_gap")
                self.assertEqual(self.send("observe")["observation"]["bed_clearance"], [12])
                self.frame(hazard)
                refused = self.send("dig", cell=12, purpose="bed")
                self.assertEqual(refused["reason"], "unsafe_clearance")
                self.assertEqual(self.send("observe")["observation"]["tasks"], [])
        self.frame("bed_gap")
        self.send("observe")
        self.assertEqual(self.send("dig", cell=12, purpose="bed")["task"]["status"], "accepted")

    def test_focus_records_only_contiguous_target_samples(self):
        self.send("hello")
        self.assertFalse(self.send("observe", cell=1024)["ok"])
        self.assertFalse(self.send("observe", cell=500)["ok"])
        first = self.send("observe", cell=8)["observation"]
        self.assertEqual(first["target"]["cell"], 8)
        self.assertNotIn("co2_fraction", first["metrics"])
        self.frame("advance_one_tick")
        self.frame("co2")
        self.send("observe", cell=8)
        self.frame("advance_one_tick")
        measured = self.send("observe", cell=8)["observation"]
        self.assertEqual(measured["metrics"]["co2_fraction"], 0.5)
        self.assertEqual(measured["metrics"]["oxygen_g"], 0)
        self.frame("advance_far")
        self.assertNotIn("co2_fraction", self.send("observe", cell=8)["observation"]["metrics"])

    def test_missing_reply_after_placement_closes_control(self):
        self.send("hello")
        self.send("arm")
        self.frame("uncertain")
        result = self.send("dig", cell=12)
        self.assertFalse(result["ok"])
        self.assertEqual(result["status"], "stopped")
        self.assertFalse(self.send("dig", cell=12)["ok"])

    def test_safety_gate_checks_the_current_scene(self):
        self.send("hello")
        self.send("arm")
        self.frame("locked")
        self.assertEqual(self.send("build", cell=20, building="GasPermeableMembrane",
                                   material="Cuprite")["reason"], "locked")
        self.send("observe")
        self.frame("unreachable")
        self.assertEqual(self.send("dig", cell=12)["reason"], "unreachable")
        self.frame("sandbox")
        self.assertEqual(self.send("observe")["reason"], "world_changed")

    def test_human_can_take_over_without_a_fresh_packet(self):
        self.send("hello")
        self.send("arm")
        (self.root / "takeover").touch()
        self.frame()
        self.assertEqual(self.send("dig", cell=12)["status"], "stopped")
        self.assertEqual(self.send("observe")["observation"]["tasks"], [])

    def test_emergency_precedes_stale_placement_plan(self):
        self.send("hello")
        self.send("arm")
        self.frame("emergency")
        self.assertEqual(self.send("dig", cell=12)["reason"], "emergency")
        self.assertTrue(self.send("pause")["ok"])
        self.assertFalse(self.send("resume")["ok"])
        obs = self.send("observe")["observation"]
        self.assertTrue(obs["emergency"])
        self.assertEqual(obs["actions"], [])

    def test_duplicate_fields_and_invalid_numbers_are_rejected(self):
        self.send("hello")
        base = dict(op="arm", session=self.session, world_id="test-world", seq=2, tick=100)
        for payload in [json.dumps(base)[:-1] + ', "op": "arm"}',
                        json.dumps(dict(base, seq=True)), json.dumps(dict(base, seq="2")),
                        json.dumps(dict(base, tick=-1)), json.dumps(dict(base, tick=1.0)),
                        " " * 2049, json.dumps(dict(base, tick=[100]))]:
            self.assertEqual(self.raw(payload)["reason"], "invalid_request")
            self.assertEqual(self.last["status"], "idle")
        self.assertTrue(self.send("arm")["ok"])

    def test_solid_is_not_a_zero_oxygen_sample(self):
        self.send("hello")
        target = self.send("observe", cell=12)["observation"]
        self.assertTrue(target["target"]["solid"])
        self.assertNotIn("oxygen_g", target["metrics"])

    def test_replay_documented_exchange(self):
        for event in json.loads((MOD / "tests/sample.json").read_text(encoding="utf-8")):
            if "event" in event:
                self.frame(event["event"])
            request = dict(event["request"], session=self.session)
            expected = dict(event["reply"], session=self.session)
            self.assertEqual(self.raw(json.dumps(request)), expected)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--managed", type=Path, required=True)
    parser.add_argument("--harness", type=Path)
    options, cases = parser.parse_known_args()
    managed = options.managed.resolve(strict=True)
    unittest.main(argv=[__file__, *cases], verbosity=2)
