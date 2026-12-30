import argparse
import json
import re
import time
import unicodedata
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from .config import get_settings
from .trello import TrelloClient, TrelloError


def normalizar_nome(texto: str) -> str:
    texto = unicodedata.normalize("NFKD", texto).casefold()
    return " ".join(re.findall(r"[^\W_]+", texto, flags=re.UNICODE))


def motivo(card: dict[str, Any], board_id: str, corte: datetime) -> str:
    if card.get("idBoard") != board_id:
        return "outro_quadro"
    if card.get("closed") is not False:
        return "arquivado_ou_estado_invalido"
    nome = card.get("name")
    if not isinstance(nome, str):
        return "titulo_invalido"
    normalizado = normalizar_nome(nome)
    if re.search(r"\b(?:tic|trivia) trens\b", normalizado):
        return "cliente_protegido"
    cliente = re.fullmatch(r"Pedido\s+\d+\s+-\s+(.+)", nome.strip(), flags=re.IGNORECASE)
    if cliente is None:
        cliente = re.fullmatch(r"PV:\s*\d+\s+(.+?)\s+JHS?", nome.strip(), flags=re.IGNORECASE)
    if not cliente or normalizar_nome(cliente[1]) in {"", "sem contato", "jh", "jhs"}:
        return "cliente_nao_identificado"
    try:
        ultima = datetime.fromisoformat(card["dateLastActivity"].replace("Z", "+00:00"))
        if ultima.tzinfo is None or ultima.utcoffset() is None:
            return "data_invalida"
    except (KeyError, TypeError, ValueError, AttributeError):
        return "data_invalida"
    return "arquivar" if ultima < corte else "atividade_recente"


def planejar(cards: list[dict[str, Any]], board_id: str, corte: datetime) -> list[dict[str, Any]]:
    return [
        {"id": card["id"], "nome": card.get("name"), "url": card.get("shortUrl"),
         "ultima_atividade": card.get("dateLastActivity"), "motivo": motivo(card, board_id, corte)}
        for card in cards
    ]


def executar(trello: TrelloClient, plano: list[dict[str, Any]], board_id: str, corte: datetime) -> None:
    for item in plano:
        if item["motivo"] != "arquivar":
            continue
        time.sleep(0.15)
        card = trello.obter_card(item["id"])
        revisao = motivo(card, board_id, corte)
        if revisao != "arquivar":
            print(json.dumps({"id": item["id"], "resultado": "preservado", "motivo": revisao}))
            continue
        time.sleep(0.15)
        trello.atualizar_card(item["id"], closed=True)
        print(json.dumps({"id": item["id"], "resultado": "arquivado"}), flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Arquiva vendas sem atividade há mais de 90 dias")
    parser.add_argument("--executar", action="store_true", help="Sem esta opção, apenas simula")
    parser.add_argument("--confirmar-quadro", help="ID do quadro, obrigatório para executar")
    args = parser.parse_args()
    settings = get_settings()
    settings.exigir_trello()
    if args.executar and args.confirmar_quadro != settings.trello_board_id:
        parser.error("Para executar, informe --confirmar-quadro com o TRELLO_BOARD_ID de vendas")
    agora = datetime.now(timezone.utc)
    corte = agora - timedelta(days=90)
    try:
        with httpx.Client(timeout=30) as client:
            trello = TrelloClient(settings.trello_api_key, settings.trello_token, client=client)
            quadro = trello.obter_quadro(settings.trello_board_id)
            if normalizar_nome(quadro["name"]) != "pedidos de venda" or quadro.get("closed") is not False:
                parser.error("Quadro diferente de Pedidos de Venda aberto; nenhuma alteração realizada")
            board_id = quadro["id"]
            cards = trello.listar_cards_abertos(board_id)
            plano = planejar(cards, board_id, corte)
            print(json.dumps({
                "modo": "execucao" if args.executar else "simulacao",
                "quadro": quadro["name"], "id_quadro": board_id,
                "corte_utc": corte.isoformat(), "limites": quadro.get("limits"),
                "resumo": dict(Counter(item["motivo"] for item in plano)), "cards": plano,
            }, ensure_ascii=True, indent=2), flush=True)
            if args.executar:
                executar(trello, plano, board_id, corte)
    except (httpx.HTTPError, TrelloError):
        raise SystemExit(
            "Falha ao acessar o Trello; execução interrompida. Revise o relatório antes de repetir."
        ) from None


if __name__ == "__main__":
    main()
