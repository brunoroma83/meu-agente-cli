"""
Módulo Web do Meu Agente CLI.
Interface web ultraleve em FastAPI simulando o terminal do BROMA Agent.
"""

from meu_agente_cli.web.server import app, run_server

__all__ = ["app", "run_server"]
