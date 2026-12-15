# -*- coding: utf-8 -*-
"""測試雙向 VRAM 防呆、100 組離線畫風包（C）、WebUI CSV/TXT 樣式表，以及 MOSS 版面 JSON Upsampler。"""
import json
import os
import tempfile
import unittest
from unittest import mock

from studio import base_styles, comfy, illust, llama_hub


class TestStylePackAndUpsampler(unittest.TestCase):
    def test_pack_loads_100_styles(self):
        packs = base_styles.pack_styles()
        self.assertEqual(len(packs), 100)
        self.assertTrue(base_styles.is_pack("pack_ukiyo_e"))
        self.assertTrue(base_styles.is_base("base_flat_color"))
        self.assertFalse(base_styles.is_base("pack_ukiyo_e"))

    def test_assemble_moss_vs_anima_with_pack(self):
        base_spec = {
            "styles": ["pack_ukiyo_e"],
            "chars": [{"name": "A", "tags": "1girl, cel shading, long black hair"}],
            "scene_tags": "3d, forest",
            "sentences": "A girl stands in a misty forest.",
        }
        # MOSS (natural): opening at very front, rendering at end, conflicting tags stripped
        moss_cfg = dict(illust.DEFAULTS, format="natural", quality="", safety="")
        r_moss = illust.assemble(dict(base_spec, format="natural"), moss_cfg)
        self.assertTrue(r_moss["positive"].startswith("A ukiyo-e woodblock print."))
        self.assertIn("washi paper grain", r_moss["positive"])
        self.assertNotIn("cel shading", r_moss["positive"].lower())
        self.assertIn("pack_ukiyo_e", r_moss["styles_used"])

        # Anima (mixed): anima_tags at front, conflicting tags stripped
        anima_cfg = dict(illust.DEFAULTS, format="mixed")
        r_anima = illust.assemble(dict(base_spec, format="mixed"), anima_cfg)
        self.assertTrue(r_anima["positive"].startswith("ukiyo-e, traditional media, flat color."))
        self.assertNotIn("cel shading", r_anima["positive"].lower())

        # Direct Python MOSS Layout JSON (moss_layout=True): zero-LLM valid JSON with separate items
        layout_cfg = dict(illust.DEFAULTS, format="natural", quality="", safety="", allow_text=True, moss_layout=True)
        layout_spec = dict(base_spec, format="natural", texts=[{"text": "招牌測試", "kind": "sign", "pos": "t", "size": "l"}])
        r_json = illust.assemble(layout_spec, layout_cfg)
        doc = json.loads(r_json["positive"])
        self.assertTrue(doc["summary"]["caption"].startswith("A ukiyo-e woodblock print."))
        self.assertIn("washi paper grain", doc["summary"]["caption"])
        labels = [it["label"] for it in doc["items"]]
        self.assertEqual(labels, ["character", "text"])
        self.assertEqual(doc["items"][1]["text"], "招牌測試")

        # moss_clean_tags=True: keeps composition+extra, drops redundant action/scene tags
        clean_cfg = dict(layout_cfg, moss_clean_tags=True)
        clean_spec = dict(layout_spec, action_tags="standing, solo", scene_tags="indoors, dim lighting",
                          composition="wide shot, rule of thirds")
        doc_clean = json.loads(illust.assemble(clean_spec, clean_cfg)["positive"])
        self.assertIn("Composition: wide shot, rule of thirds.", doc_clean["summary"]["caption"])
        self.assertNotIn("Scene elements:", doc_clean["summary"]["caption"])
        self.assertNotIn("standing", doc_clean["summary"]["caption"])

    def test_pick_passages_character_mode_prioritizes_named_characters(self):
        text = (
            "天色陰沉，街道上空無一人，只有遠處的鐘樓在霧中若隱若現，石板路反射著微弱的冷光，風吹過屋簷發出低鳴，空氣裡瀰漫著潮濕的氣味，街角的路燈閃爍了兩下，落葉沿著排水溝緩緩滑動，整座城市彷彿陷入了漫長的沉睡之中。\n\n"
            "林晚推開厚重的木門，快步走到工作檯前，眼神冷靜地盯著桌上的銀盤。沈青從陰影裡跨出一步，抬手將一只銅製齒輪輕輕推到她面前，兩人在微暗的燈光下對視片刻，空氣瞬間緊繃起來，窗外傳來馬車駛過石板路的聲響。"
        )
        specs = [
            {"name": "林晚", "tokens": ["林晚"], "weight": 3.0},
            {"name": "沈青", "tokens": ["沈青"], "weight": 2.3},
        ]
        picks = illust.pick_passages(text, mode="character", char_specs=specs, top=2)
        self.assertTrue(picks)
        self.assertEqual(picks[0]["characters"], ["林晚", "沈青"])
        self.assertIn("出場：林晚、沈青", picks[0]["reasons"])

    def test_load_sheet_csv_and_txt(self):
        with tempfile.TemporaryDirectory() as td:
            csv_p = os.path.join(td, "styles.csv")
            with open(csv_p, "w", encoding="utf-8-sig") as f:
                f.write("name,prompt,negative_prompt\n")
                f.write("Noir,\"noir comic, {prompt}\",\"pastel colors\"\n")
            st_csv = illust.load_sheet(csv_p)
            self.assertEqual(len(st_csv), 1)
            self.assertEqual(st_csv[0]["name"], "Noir")
            self.assertEqual(st_csv[0]["negative"], "pastel colors")

            txt_p = os.path.join(td, "art_style.txt")
            with open(txt_p, "w", encoding="utf-8-sig") as f:
                f.write("a watercolor painting\n\na ukiyo-e woodblock print\n")
            st_txt = illust.load_sheet(txt_p)
            self.assertEqual(len(st_txt), 2)
            self.assertEqual(st_txt[0]["natural"], "a watercolor painting")

    def test_moss_upsampler_modes_and_anima_system_prompt(self):
        wf_moss = {
            "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": "qwen3.5_9b.safetensors", "type": "moss_image"}},
            "5": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["2", 0], "text": ""}},
        }
        # Default MOSS mode -> layout_json + PreviewAny
        wf1 = {k: {"class_type": v["class_type"], "inputs": dict(v["inputs"])} for k, v in wf_moss.items()}
        gid, pvid = comfy._add_upsampler(wf1, ["5"], {"kind": "moss", "upsampler": True}, "a ukiyo-e woodblock print, 1girl")
        sys_txt = wf1["951"]["inputs"]["value"]
        self.assertIn("MOSS-Image layout prompt", sys_txt)
        self.assertEqual(wf1[gid]["inputs"]["clip"], ["2", 0])  # reuses MOSS CLIP
        self.assertEqual(wf1[pvid]["class_type"], "PreviewAny")
        self.assertEqual(wf1[pvid]["inputs"]["source"], [gid, 0])
        got_txt = comfy.extract_upsampled_text({"outputs": {pvid: {"text": ['{"summary":{"caption":"test"}}']}}}, wf1)
        self.assertEqual(got_txt, '{"summary":{"caption":"test"}}')

        # Prose MOSS mode -> prose
        wf2 = {k: {"class_type": v["class_type"], "inputs": dict(v["inputs"])} for k, v in wf_moss.items()}
        comfy._add_upsampler(wf2, ["5"], {"kind": "moss", "upsampler": True, "upsampler_mode": "prose"}, "a girl")
        self.assertIn("English plain prose", wf2["951"]["inputs"]["value"])

        # Anima mode -> separate upsampler_clip + anima system prompt
        wf3 = {"5": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["2", 0], "text": ""}}}
        comfy._add_upsampler(wf3, ["5"], {"kind": "anima", "upsampler": True, "upsampler_clip": "qwen3.5_9b.safetensors"}, "1girl")
        self.assertIn("Danbooru tags", wf3["951"]["inputs"]["value"])
        self.assertIn("950", wf3)  # separate CLIPLoader


class TestVramGuard(unittest.TestCase):
    def test_gpu_llm_processes_filters_non_llm(self):
        fake_csv = "111, C:\\AI\\Basalt\\bin\\basalt.exe, 14500\n222, C:\\Windows\\dwm.exe, 200\n333, C:\\llama\\llama-server.exe, 8192\n"
        with mock.patch.object(llama_hub.subprocess, "check_output", return_value=fake_csv), \
             mock.patch.object(llama_hub, "_proc_running", return_value=False):
            procs = llama_hub.gpu_llm_processes()
        self.assertEqual(len(procs), 2)
        self.assertEqual(procs[0]["pid"], 111)
        self.assertEqual(procs[0]["name"], "basalt.exe")
        self.assertEqual(procs[1]["pid"], 333)
        self.assertEqual(procs[1]["name"], "llama-server.exe")

    def test_release_never_kills_non_llm_pid(self):
        with mock.patch.object(llama_hub, "_proc_running", return_value=False), \
             mock.patch.object(llama_hub, "_pid_image_name", return_value="notepad.exe"), \
             mock.patch.object(llama_hub.subprocess, "run") as m_run:
            res = llama_hub.release_for_image(stop_managed=False, kill_external_pids=[99999])
        self.assertEqual(res["killed_pids"], [])
        self.assertEqual(len(res["failed"]), 1)
        m_run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
