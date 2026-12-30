from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch

import httpx
import pytest

from bling_trello_sync.arquivar import executar, main, motivo, planejar
from bling_trello_sync.trello import TrelloClient

CORTE = datetime(2026, 10, 1, tzinfo=timezone.utc)


def card(**campos):
    return {"id": "card1", "idBoard": "vendas", "closed": False,
            "name": "Pedido 123 - Outro Cliente", "dateLastActivity": "2026-09-01T10:00:00Z",
            **campos}


@pytest.mark.parametrize("cliente", [
    "TIC TRENS S.A", "TRIVIA TRENS S.A", "tic trens s/a", "TRIVIA  TRENS S. A.",
])
@pytest.mark.parametrize("formato", ["Pedido 123 - {}", "PV:  123  {}  JH", "PV:123 {} JHS"])
def test_preserva_protegidos(cliente, formato):
    assert motivo(card(name=formato.format(cliente)), "vendas", CORTE) == "cliente_protegido"


@pytest.mark.parametrize("campos,esperado", [
    ({}, "arquivar"),
    ({"closed": True}, "arquivado_ou_estado_invalido"),
    ({"closed": None}, "arquivado_ou_estado_invalido"),
    ({"idBoard": "compras"}, "outro_quadro"),
    ({"name": "Compra 123 - Outro Cliente"}, "cliente_nao_identificado"),
    ({"name": "PV: 1234  CLIENTE EXEMPLO S A   JH"}, "arquivar"),
    ({"name": "PV:5678 CLIENTE INDUSTRIAL LTDA JHS"}, "arquivar"),
    ({"name": "PV:  9012  Cliente   JHS"}, "arquivar"),
    ({"name": "PV: 123 Sem contato JH"}, "cliente_nao_identificado"),
    ({"name": "PV: 123 JH"}, "cliente_nao_identificado"),
    ({"name": "PV: 123 Cliente"}, "cliente_nao_identificado"),
    ({"name": "PV: 123 ... JHS"}, "cliente_nao_identificado"),
    ({"name": "Pedido 123 - Sem contato"}, "cliente_nao_identificado"),
    ({"name": "Pedido 123 - ..."}, "cliente_nao_identificado"),
    ({"name": None}, "titulo_invalido"),
    ({"dateLastActivity": None}, "data_invalida"),
    ({"dateLastActivity": "invalido"}, "data_invalida"),
    ({"dateLastActivity": "2026-01-01"}, "data_invalida"),
    ({"dateLastActivity": CORTE.isoformat()}, "atividade_recente"),
    ({"dateLastActivity": (CORTE + timedelta(seconds=1)).isoformat()}, "atividade_recente"),
    ({"dateLastActivity": "2026-09-30T22:00:00-03:00"}, "atividade_recente"),
])
def test_regras(campos, esperado):
    assert motivo(card(**campos), "vendas", CORTE) == esperado


def test_simulacao_nao_altera():
    original = card()
    plano = planejar([original], "vendas", CORTE)
    assert plano[0]["motivo"] == "arquivar"
    assert original == card()


@pytest.mark.parametrize("campos", [
    {"name": "Pedido 123 - TIC TRENS S.A"},
    {"dateLastActivity": CORTE.isoformat()},
    {"idBoard": "compras"},
    {"closed": True},
])
def test_revalida_antes_de_arquivar(campos):
    trello = Mock()
    trello.obter_card.return_value = card(**campos)
    with patch("bling_trello_sync.arquivar.time.sleep"):
        executar(trello, planejar([card()], "vendas", CORTE), "vendas", CORTE)
    trello.atualizar_card.assert_not_called()


def test_arquiva_somente_elegiveis():
    trello = Mock()
    trello.obter_card.return_value = card()
    cards = [card(), card(id="protegido", name="Pedido 12 - TRIVIA TRENS S.A")]
    with patch("bling_trello_sync.arquivar.time.sleep"):
        executar(trello, planejar(cards, "vendas", CORTE), "vendas", CORTE)
    trello.obter_card.assert_called_once_with("card1")
    trello.atualizar_card.assert_called_once_with("card1", closed=True)


def test_api_busca_todas_listas_e_data_da_atividade():
    def responder(request):
        assert request.url.path == "/1/boards/vendas/cards/open"
        assert "dateLastActivity" in request.url.params["fields"]
        assert "idBoard" in request.url.params["fields"]
        return httpx.Response(200, json=[card()])

    with httpx.Client(transport=httpx.MockTransport(responder)) as client:
        assert TrelloClient("key", "token", client).listar_cards_abertos("vendas") == [card()]


@pytest.mark.parametrize("args", [[], ["--executar", "--confirmar-quadro", "vendas"]])
def test_main_simula_por_padrao(args):
    settings = Mock(trello_board_id="vendas")
    trello = Mock()
    trello.obter_quadro.return_value = {"id": "vendas", "name": "Pedidos de Venda", "closed": False}
    trello.listar_cards_abertos.return_value = [card()]
    with (
        patch("sys.argv", ["arquivar", *args]),
        patch("bling_trello_sync.arquivar.get_settings", return_value=settings),
        patch("bling_trello_sync.arquivar.TrelloClient", return_value=trello),
        patch("bling_trello_sync.arquivar.executar") as aplicar,
    ):
        main()
    assert aplicar.call_count == int(bool(args))
    trello.atualizar_card.assert_not_called()


def test_execucao_exige_confirmacao():
    with (
        patch("sys.argv", ["arquivar", "--executar"]),
        patch("bling_trello_sync.arquivar.get_settings", return_value=Mock(trello_board_id="vendas")),
        patch("bling_trello_sync.arquivar.TrelloClient") as trello,
        pytest.raises(SystemExit),
    ):
        main()
    trello.assert_not_called()


def test_recusa_quadro_errado():
    trello = Mock()
    trello.obter_quadro.return_value = {"id": "vendas", "name": "Compras", "closed": False}
    with (
        patch("sys.argv", ["arquivar"]),
        patch("bling_trello_sync.arquivar.get_settings", return_value=Mock(trello_board_id="vendas")),
        patch("bling_trello_sync.arquivar.TrelloClient", return_value=trello),
        pytest.raises(SystemExit),
    ):
        main()
    trello.listar_cards_abertos.assert_not_called()
    trello.atualizar_card.assert_not_called()
