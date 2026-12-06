"""
Módulo de Síntese de Voz (Text-to-Speech - TTS)
Utiliza a biblioteca edge-tts para gerar áudios em MP3 de alta fidelidade
com vozes neurais em português brasileiro (pt-BR), com fallback automático
para gTTS caso o serviço do Edge TTS fique indisponível.
"""

import asyncio
import logging
import os
import re
from contextvars import ContextVar
from datetime import datetime
from pathlib import Path
from typing import Optional, Tuple

try:
    import edge_tts
except ImportError:
    edge_tts = None

try:
    from gtts import gTTS
except ImportError:
    gTTS = None

logger = logging.getLogger(__name__)

# Mapeamento de vozes amigáveis
VOICES = {
    "francisca": "pt-BR-FranciscaNeural",
    "feminina": "pt-BR-FranciscaNeural",
    "antonio": "pt-BR-AntonioNeural",
    "masculina": "pt-BR-AntonioNeural",
    "thalita": "pt-BR-ThalitaNeural",
}
DEFAULT_VOICE = "pt-BR-FranciscaNeural"

# Diretório padrão para armazenamento de áudios gerados
PROJECT_ROOT = Path(__file__).parent.parent.parent.resolve()
TTS_OUTPUT_DIR = PROJECT_ROOT / "uploads" / "archive" / "audio" / "tts"


def get_voice_identifier(voice_name: Optional[str]) -> str:
    """Retorna o identificador oficial do edge-tts para o nome da voz fornecido."""
    if not voice_name:
        return DEFAULT_VOICE
    v_clean = voice_name.strip().lower()
    return VOICES.get(v_clean, voice_name if "Neural" in voice_name else DEFAULT_VOICE)


def _resolve_gtts_lang_tld(voice_id: str) -> Tuple[str, str]:
    """Infere idioma e TLD do gTTS a partir do identificador de voz (ex: pt-BR-FranciscaNeural)."""
    v_lower = (voice_id or "").lower()
    if v_lower.startswith("pt-br"):
        return "pt", "com.br"
    if v_lower.startswith("pt-pt"):
        return "pt", "pt"
    if v_lower.startswith("en-"):
        return "en", "com"
    if v_lower.startswith("es-"):
        return "es", "com"
    return "pt", "com.br"


def sanitize_filename(title: str) -> str:
    """Gera um nome de arquivo seguro a partir do título."""
    clean = re.sub(r'[^a-zA-Z0-9_\-]', '_', title)
    clean = re.sub(r'_+', '_', clean).strip('_')
    return clean[:40] if clean else "audio"


async def _synthesize_async(text: str, output_path: str, voice: str, rate: str = "+0%") -> str:
    """Executa a síntese de fala assíncrona usando edge-tts."""
    if edge_tts is None:
        raise RuntimeError("A biblioteca 'edge-tts' não está instalada. Execute 'uv add edge-tts'.")

    communicate = edge_tts.Communicate(text, voice, rate=rate)
    await communicate.save(output_path)
    if not os.path.exists(output_path) or os.path.getsize(output_path) == 0:
        raise RuntimeError("edge-tts gerou um arquivo de áudio vazio.")
    return output_path


def _synthesize_edge_tts(text: str, output_path: str, voice_id: str, rate: str = "+0%") -> str:
    """Executa o edge-tts lidando com event loop asyncio já ativo (ex: Telegram / FastAPI)."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None

    if loop and loop.is_running():
        import concurrent.futures
        with concurrent.futures.ThreadPoolExecutor() as pool:
            future = pool.submit(lambda: asyncio.run(_synthesize_async(text, output_path, voice_id, rate)))
            return future.result()
    return asyncio.run(_synthesize_async(text, output_path, voice_id, rate))


def _synthesize_gtts(text: str, output_path: str, voice_id: str) -> str:
    """Fallback de síntese de fala usando Google Text-to-Speech (gTTS)."""
    if gTTS is None:
        raise RuntimeError("A biblioteca de fallback 'gtts' não está instalada. Execute 'uv add gtts'.")

    lang, tld = _resolve_gtts_lang_tld(voice_id)
    tts_obj = gTTS(text=text, lang=lang, tld=tld)
    tts_obj.save(output_path)
    if not os.path.exists(output_path) or os.path.getsize(output_path) == 0:
        raise RuntimeError("gTTS gerou um arquivo de áudio vazio.")
    return output_path


def _cleanup_partial_file(path: str) -> None:
    """Remove arquivo parcial/corrompido deixado por tentativa falha de TTS."""
    try:
        if os.path.exists(path):
            os.remove(path)
    except OSError:
        pass


def synthesize_speech(
    text: str,
    output_path: Optional[str] = None,
    voice: str = "francisca",
    rate: str = "+0%",
    title: Optional[str] = None
) -> str:
    """
    Sintetiza texto em arquivo de áudio MP3.
    Tenta primeiro com edge-tts (vozes neurais) e faz fallback automático para gTTS em caso de falha.
    Retorna o caminho absoluto do arquivo MP3 gerado.
    """
    if not text or not text.strip():
        raise ValueError("O texto para síntese de áudio não pode ser vazio.")

    TTS_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    voice_id = get_voice_identifier(voice)

    if output_path is None:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        file_slug = sanitize_filename(title or "audio_resumo")
        output_path = str((TTS_OUTPUT_DIR / f"{timestamp}_{file_slug}.mp3").resolve())
    else:
        out_p = Path(output_path)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        output_path = str(out_p.resolve())

    try:
        res_path = _synthesize_edge_tts(text, output_path, voice_id, rate)
        _last_tts_engine_var.set("edge-tts")
    except Exception as edge_err:
        _cleanup_partial_file(output_path)
        logger.warning(
            "Falha no edge-tts (%s). Acionando fallback automático via gTTS...",
            edge_err,
        )
        try:
            res_path = _synthesize_gtts(text, output_path, voice_id)
            _last_tts_engine_var.set("gtts")
        except Exception as gtts_err:
            _cleanup_partial_file(output_path)
            raise RuntimeError(
                f"Falha no edge-tts ({edge_err}) e também no fallback gTTS ({gtts_err})."
            ) from gtts_err

    set_last_generated_audio(res_path)
    return res_path


# Armazena por contexto/thread o último arquivo de áudio gerado para entrega direta (evita race condition)
_last_generated_audio_var: ContextVar[Optional[str]] = ContextVar("tts_last_generated_audio", default=None)
_last_tts_engine_var: ContextVar[Optional[str]] = ContextVar("tts_last_engine", default=None)


def set_last_generated_audio(path: str):
    _last_generated_audio_var.set(path)


def get_last_generated_audio() -> Optional[str]:
    return _last_generated_audio_var.get()


def get_last_tts_engine() -> Optional[str]:
    """Retorna o motor usado na última síntese ('edge-tts' ou 'gtts')."""
    return _last_tts_engine_var.get()


def pop_last_generated_audio() -> Optional[str]:
    """Retorna e limpa o caminho do último áudio sintetizado no contexto atual."""
    path = _last_generated_audio_var.get()
    _last_generated_audio_var.set(None)
    return path

