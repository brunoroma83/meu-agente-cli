import tempfile
import unittest
from pathlib import Path
from unittest import mock

from meu_agente_cli import llm, tools, tts


class TestTTSFallback(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)

    def tearDown(self):
        tts.pop_last_generated_audio()
        self._tmp.cleanup()

    def test_synthesize_speech_uses_edge_tts_primary(self):
        out_path = self.tmp_dir / "primary.mp3"

        def fake_edge(text, output_path, voice_id, rate):
            Path(output_path).write_bytes(b"ID3-edge-audio")
            return output_path

        with mock.patch.object(tts, "_synthesize_edge_tts", side_effect=fake_edge) as m_edge, \
             mock.patch.object(tts, "_synthesize_gtts") as m_gtts:
            result = tts.synthesize_speech("Olá mundo", output_path=str(out_path), voice="francisca")

        self.assertEqual(Path(result), out_path.resolve())
        self.assertEqual(tts.get_last_tts_engine(), "edge-tts")
        self.assertEqual(tts.get_last_generated_audio(), str(out_path.resolve()))
        m_edge.assert_called_once()
        m_gtts.assert_not_called()

    def test_synthesize_speech_falls_back_to_gtts_on_edge_failure(self):
        out_path = self.tmp_dir / "fallback.mp3"

        def failing_edge(text, output_path, voice_id, rate):
            # Simula arquivo parcial de 0 bytes deixado antes de lançar 403
            Path(output_path).write_bytes(b"")
            raise RuntimeError("403, message='Invalid response status'")

        def fake_gtts(text, output_path, voice_id):
            Path(output_path).write_bytes(b"ID3-gtts-audio")
            return output_path

        with mock.patch.object(tts, "_synthesize_edge_tts", side_effect=failing_edge), \
             mock.patch.object(tts, "_synthesize_gtts", side_effect=fake_gtts) as m_gtts:
            result = tts.synthesize_speech("Texto de teste", output_path=str(out_path), voice="antonio")

        self.assertEqual(Path(result), out_path.resolve())
        self.assertEqual(out_path.read_bytes(), b"ID3-gtts-audio")
        self.assertEqual(tts.get_last_tts_engine(), "gtts")
        m_gtts.assert_called_once_with("Texto de teste", str(out_path.resolve()), "pt-BR-AntonioNeural")

    def test_synthesize_speech_raises_when_both_engines_fail(self):
        out_path = self.tmp_dir / "both_fail.mp3"

        with mock.patch.object(tts, "_synthesize_edge_tts", side_effect=RuntimeError("edge 403")), \
             mock.patch.object(tts, "_synthesize_gtts", side_effect=RuntimeError("gtts timeout")):
            with self.assertRaises(RuntimeError) as ctx:
                tts.synthesize_speech("Texto", output_path=str(out_path))

        msg = str(ctx.exception)
        self.assertIn("edge 403", msg)
        self.assertIn("gtts timeout", msg)
        self.assertFalse(out_path.exists())

    def test_tts_tool_reports_fallback_engine(self):
        out_path = self.tmp_dir / "tool_fallback.mp3"
        out_path.write_bytes(b"0" * 2048)

        with mock.patch.object(tts, "synthesize_speech", return_value=str(out_path)), \
             mock.patch.object(tts, "get_last_tts_engine", return_value="gtts"):
            res = tools.tts_tool(text="Teste", voice="francisca", title="teste")

        self.assertIn("[SUCCESS]", res)
        self.assertIn("Google TTS pt-BR (fallback automático)", res)

    def test_resolve_gtts_lang_tld(self):
        self.assertEqual(tts._resolve_gtts_lang_tld("pt-BR-FranciscaNeural"), ("pt", "com.br"))
        self.assertEqual(tts._resolve_gtts_lang_tld("pt-PT-RaquelNeural"), ("pt", "pt"))
        self.assertEqual(tts._resolve_gtts_lang_tld("en-US-AriaNeural"), ("en", "com"))
        self.assertEqual(tts._resolve_gtts_lang_tld("es-ES-ElviraNeural"), ("es", "com"))


class TestTTSToolParser(unittest.TestCase):
    def test_parse_tts_tool_with_raw_newlines_does_not_swallow_voice_and_title(self):
        raw_response = (
            '{\n'
            '  "tool": "tts_tool",\n'
            '  "args": {\n'
            '    "text": "O Último Backup\n\n'
            'Na noite fria em que o servidor caiu,\n'
            'o agente acordou quando tudo sumiu.",\n'
            '    "voice": "francisca",\n'
            '    "title": "o_ultimo_backup"\n'
            '  }\n'
            '}'
        )
        parsed = llm.parse_tool_call(raw_response)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["tool"], "tts_tool")
        self.assertEqual(parsed["args"]["voice"], "francisca")
        self.assertEqual(parsed["args"]["title"], "o_ultimo_backup")
        self.assertNotIn('"voice"', parsed["args"]["text"])
        self.assertNotIn('"title"', parsed["args"]["text"])
        self.assertTrue(parsed["args"]["text"].endswith("sumiu."))

    def test_parse_tts_tool_with_unescaped_quotes_and_sibling_fields(self):
        raw_response = (
            '```json\n'
            '{\n'
            '  "tool": "tts_tool",\n'
            '  "args": {\n'
            '    "text": "Ele disse "olá"\n'
            'e continuou narrando.",\n'
            '    "voice": "antonio",\n'
            '    "title": "dialogo"\n'
            '  }\n'
            '}\n'
            '```'
        )
        parsed = llm.parse_tool_call(raw_response)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["tool"], "tts_tool")
        self.assertEqual(parsed["args"]["voice"], "antonio")
        self.assertEqual(parsed["args"]["title"], "dialogo")
        self.assertIn('Ele disse "olá"', parsed["args"]["text"])
        self.assertNotIn('"voice"', parsed["args"]["text"])
        self.assertNotIn('"title"', parsed["args"]["text"])

    def test_parse_tts_tool_when_text_is_last_field_with_unescaped_quotes(self):
        raw_response = (
            '{\n'
            '  "tool": "tts_tool",\n'
            '  "args": {\n'
            '    "voice": "francisca",\n'
            '    "title": "nota",\n'
            '    "text": "Citação "importante" no fim."\n'
            '  }\n'
            '}'
        )
        parsed = llm.parse_tool_call(raw_response)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["tool"], "tts_tool")
        self.assertEqual(parsed["args"]["voice"], "francisca")
        self.assertEqual(parsed["args"]["title"], "nota")
        self.assertEqual(parsed["args"]["text"], 'Citação "importante" no fim.')


if __name__ == "__main__":
    unittest.main()
