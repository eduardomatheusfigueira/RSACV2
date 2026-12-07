#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""
"Esqueci minha senha" — o fluxo de ponta a ponta e as garantias dele.

O que se verifica aqui é o que torna seguro deixar três rotas públicas
mexerem em credencial:

  * o pedido não diz se a conta existe;
  * o token chega só por e-mail, vale uma vez, vence, e o banco guarda o hash;
  * redefinir derruba as sessões abertas e o bloqueio por tentativas;
  * a política de senha vale, e uma senha recusada não queima o link;
  * o link do e-mail não obedece ao cabeçalho `Host` de quem pediu;
  * sem SMTP, nada é emitido e a resposta diz a quem recorrer.
"""

from __future__ import annotations

import re
from datetime import timedelta

import pytest

from app.config import settings
from app.infrastructure.persistence.models import (
    LoginAttemptModel,
    PasswordResetTokenModel,
    UserModel,
)
from app.security.middleware import _familia_da_rota
from app.security.sessions import LOGIN_MAX_ATTEMPTS, hash_token
from app.services import recuperacao_de_senha
from tests.conftest import RESEARCHER_ID_TESTE, RESEARCHER_USERNAME, SENHA_TESTE

PEDIR = "/api/v1/auth/password-reset/request"
CONFERIR = "/api/v1/auth/password-reset/verify"
CONFIRMAR = "/api/v1/auth/password-reset/confirm"
LOGIN = "/api/v1/auth/login"

EMAIL_DA_CONTA = "Pesquisadora@Exemplo.br"
SENHA_NOVA = "uma-senha-nova-bem-longa"
BASE_CONFIGURADA = "https://revsist.exemplo.br"


@pytest.fixture
def caixa_de_saida(monkeypatch):
    """Liga o SMTP (de mentira) e guarda o que seria enviado."""
    enviados: list[dict] = []

    def _enviar(**kwargs):
        enviados.append(kwargs)
        return recuperacao_de_senha.email_service.ResultadoDeEnvio(
            True, "E-mail enviado.", kwargs["destinatario"]
        )

    monkeypatch.setattr(settings, "smtp_host", "smtp.exemplo.br")
    monkeypatch.setattr(settings, "smtp_from_email", "naoresponda@exemplo.br")
    monkeypatch.setattr(settings, "public_base_url", BASE_CONFIGURADA)
    monkeypatch.setattr(recuperacao_de_senha.email_service, "enviar", _enviar)
    return enviados


@pytest.fixture
def sem_smtp(monkeypatch):
    monkeypatch.setattr(settings, "smtp_host", "")
    monkeypatch.setattr(settings, "smtp_from_email", "")


@pytest.fixture
def conta_com_email(db_session, contas):
    user = db_session.query(UserModel).filter(UserModel.id == RESEARCHER_ID_TESTE).one()
    user.email = EMAIL_DA_CONTA
    db_session.commit()
    return user


def _token_do_email(mensagem: dict) -> str:
    m = re.search(r"/app/#/redefinir-senha/([A-Za-z0-9_-]+)", mensagem["texto"])
    assert m, "o e-mail não trouxe o link de redefinição"
    return m.group(1)


async def _pedir_e_capturar(client, caixa, identificador=RESEARCHER_USERNAME) -> str:
    antes = len(caixa)
    res = await client.post(PEDIR, json={"identifier": identificador})
    assert res.status_code == 202
    assert len(caixa) == antes + 1, "o pedido deveria ter gerado um e-mail"
    return _token_do_email(caixa[-1])


# ── Status ────────────────────────────────────────────────────────────

@pytest.mark.anyio
async def test_status_informa_se_ha_recuperacao_por_email(anon_client, sem_smtp, monkeypatch):
    res = await anon_client.get("/api/v1/auth/status")
    assert res.json()["password_reset_email_enabled"] is False

    monkeypatch.setattr(settings, "smtp_host", "smtp.exemplo.br")
    monkeypatch.setattr(settings, "smtp_from_email", "naoresponda@exemplo.br")
    res = await anon_client.get("/api/v1/auth/status")
    assert res.json()["password_reset_email_enabled"] is True


# ── Sem SMTP ──────────────────────────────────────────────────────────

@pytest.mark.anyio
async def test_sem_smtp_nada_e_emitido_e_a_resposta_orienta(
    anon_client, db_session, conta_com_email, sem_smtp
):
    res = await anon_client.post(PEDIR, json={"identifier": RESEARCHER_USERNAME})
    assert res.status_code == 202
    corpo = res.json()
    assert corpo["email_delivery_enabled"] is False
    assert "administrador" in corpo["message"]
    assert db_session.query(PasswordResetTokenModel).count() == 0


# ── Não é oráculo ─────────────────────────────────────────────────────

@pytest.mark.anyio
async def test_resposta_identica_exista_a_conta_ou_nao(anon_client, conta_com_email, caixa_de_saida):
    existe = await anon_client.post(PEDIR, json={"identifier": RESEARCHER_USERNAME})
    nao_existe = await anon_client.post(PEDIR, json={"identifier": "conta-que-nao-existe"})
    email_desconhecido = await anon_client.post(PEDIR, json={"identifier": "ninguem@exemplo.br"})

    assert existe.status_code == nao_existe.status_code == email_desconhecido.status_code == 202
    assert existe.json() == nao_existe.json() == email_desconhecido.json()
    # Só a conta real recebeu algo.
    assert [m["destinatario"] for m in caixa_de_saida] == [EMAIL_DA_CONTA]


@pytest.mark.anyio
async def test_conta_sem_email_ou_inativa_nao_recebe_nada(
    anon_client, db_session, contas, caixa_de_saida
):
    # O pesquisador de teste nasce sem e-mail.
    res = await anon_client.post(PEDIR, json={"identifier": RESEARCHER_USERNAME})
    assert res.status_code == 202

    user = db_session.query(UserModel).filter(UserModel.id == RESEARCHER_ID_TESTE).one()
    user.email = EMAIL_DA_CONTA
    user.is_active = False
    db_session.commit()
    res = await anon_client.post(PEDIR, json={"identifier": RESEARCHER_USERNAME})
    assert res.status_code == 202

    assert caixa_de_saida == []
    assert db_session.query(PasswordResetTokenModel).count() == 0


# ── O fluxo inteiro ───────────────────────────────────────────────────

@pytest.mark.anyio
async def test_fluxo_completo_redefine_e_encerra_sessoes(
    anon_client, researcher_client, db_session, conta_com_email, caixa_de_saida
):
    # Uma sessão aberta antes da redefinição.
    assert (await researcher_client.get("/api/v1/auth/me")).status_code == 200

    token = await _pedir_e_capturar(anon_client, caixa_de_saida)
    assert caixa_de_saida[-1]["destinatario"] == EMAIL_DA_CONTA

    assert (await anon_client.post(CONFERIR, json={"token": token})).status_code == 200

    res = await anon_client.post(CONFIRMAR, json={"token": token, "new_password": SENHA_NOVA})
    assert res.status_code == 200, res.text
    assert res.json()["username"] == RESEARCHER_USERNAME

    # A sessão antiga caiu.
    assert (await researcher_client.get("/api/v1/auth/me")).status_code == 401

    # A senha velha não entra mais; a nova entra.
    velha = await anon_client.post(LOGIN, json={"username": RESEARCHER_USERNAME, "password": SENHA_TESTE})
    assert velha.status_code == 401
    nova = await anon_client.post(LOGIN, json={"username": RESEARCHER_USERNAME, "password": SENHA_NOVA})
    assert nova.status_code == 200


@pytest.mark.anyio
async def test_pedido_por_email_ignora_maiusculas(anon_client, conta_com_email, caixa_de_saida):
    token = await _pedir_e_capturar(anon_client, caixa_de_saida, identificador="pesquisadora@exemplo.BR")
    res = await anon_client.post(CONFIRMAR, json={"token": token, "new_password": SENHA_NOVA})
    assert res.status_code == 200


@pytest.mark.anyio
async def test_link_e_de_uso_unico(anon_client, conta_com_email, caixa_de_saida):
    token = await _pedir_e_capturar(anon_client, caixa_de_saida)
    primeira = await anon_client.post(CONFIRMAR, json={"token": token, "new_password": SENHA_NOVA})
    assert primeira.status_code == 200

    segunda = await anon_client.post(
        CONFIRMAR, json={"token": token, "new_password": "outra-senha-qualquer-longa"}
    )
    assert segunda.status_code == 400
    assert (await anon_client.post(CONFERIR, json={"token": token})).status_code == 400


@pytest.mark.anyio
async def test_link_vencido_e_recusado(anon_client, db_session, conta_com_email, caixa_de_saida):
    token = await _pedir_e_capturar(anon_client, caixa_de_saida)
    registro = db_session.query(PasswordResetTokenModel).one()
    registro.expires_at = registro.created_at - timedelta(minutes=1)
    db_session.commit()

    res = await anon_client.post(CONFIRMAR, json={"token": token, "new_password": SENHA_NOVA})
    assert res.status_code == 400


@pytest.mark.anyio
async def test_pedido_novo_invalida_o_anterior(anon_client, conta_com_email, caixa_de_saida):
    antigo = await _pedir_e_capturar(anon_client, caixa_de_saida)
    novo = await _pedir_e_capturar(anon_client, caixa_de_saida)
    assert antigo != novo

    assert (await anon_client.post(CONFERIR, json={"token": antigo})).status_code == 400
    assert (await anon_client.post(CONFERIR, json={"token": novo})).status_code == 200


@pytest.mark.anyio
async def test_banco_guarda_so_o_hash(anon_client, db_session, conta_com_email, caixa_de_saida):
    token = await _pedir_e_capturar(anon_client, caixa_de_saida)
    registro = db_session.query(PasswordResetTokenModel).one()
    assert registro.token_hash == hash_token(token)
    assert token not in registro.token_hash


# ── Política de senha ─────────────────────────────────────────────────

@pytest.mark.anyio
async def test_senha_fraca_e_recusada_e_o_link_continua_valendo(
    anon_client, conta_com_email, caixa_de_saida
):
    token = await _pedir_e_capturar(anon_client, caixa_de_saida)

    curta = await anon_client.post(CONFIRMAR, json={"token": token, "new_password": "curta"})
    assert curta.status_code == 422
    assert "12" in curta.json()["detail"]

    # O link não foi queimado pela tentativa recusada.
    boa = await anon_client.post(CONFIRMAR, json={"token": token, "new_password": SENHA_NOVA})
    assert boa.status_code == 200


# ── Bloqueio por tentativas ───────────────────────────────────────────

async def _bloquear(client) -> None:
    for _ in range(LOGIN_MAX_ATTEMPTS):
        await client.post(LOGIN, json={"username": RESEARCHER_USERNAME, "password": "senha-errada-x"})


@pytest.mark.anyio
async def test_redefinir_limpa_o_bloqueio_de_login(
    anon_client, db_session, conta_com_email, caixa_de_saida, monkeypatch
):
    # O limitador por origem do middleware é outro mecanismo; desligado aqui
    # para o teste enxergar só o bloqueio da conta.
    monkeypatch.setattr(settings, "rate_limit_enabled", False)
    await _bloquear(anon_client)
    bloqueado = await anon_client.post(LOGIN, json={"username": RESEARCHER_USERNAME, "password": SENHA_TESTE})
    assert bloqueado.status_code == 429

    token = await _pedir_e_capturar(anon_client, caixa_de_saida)
    res = await anon_client.post(CONFIRMAR, json={"token": token, "new_password": SENHA_NOVA})
    assert res.status_code == 200

    assert (
        db_session.query(LoginAttemptModel)
        .filter(LoginAttemptModel.username == RESEARCHER_USERNAME, LoginAttemptModel.successful == False)  # noqa: E712
        .count()
        == 0
    )
    entrou = await anon_client.post(LOGIN, json={"username": RESEARCHER_USERNAME, "password": SENHA_NOVA})
    assert entrou.status_code == 200


@pytest.mark.anyio
async def test_redefinicao_pelo_administrador_tambem_limpa_o_bloqueio(
    async_client, anon_client, contas, monkeypatch
):
    monkeypatch.setattr(settings, "rate_limit_enabled", False)
    await _bloquear(anon_client)

    res = await async_client.post(
        f"/api/v1/auth/users/{RESEARCHER_ID_TESTE}/reset-password",
        json={"new_password": SENHA_NOVA},
    )
    assert res.status_code == 200

    entrou = await anon_client.post(LOGIN, json={"username": RESEARCHER_USERNAME, "password": SENHA_NOVA})
    assert entrou.status_code == 200


# ── Abuso ─────────────────────────────────────────────────────────────

@pytest.mark.anyio
async def test_teto_de_pedidos_por_conta_protege_a_caixa_de_entrada(
    anon_client, conta_com_email, caixa_de_saida
):
    for _ in range(recuperacao_de_senha.MAX_PEDIDOS_POR_HORA + 2):
        res = await anon_client.post(PEDIR, json={"identifier": RESEARCHER_USERNAME})
        assert res.status_code == 202  # a resposta não muda ao atingir o teto
    assert len(caixa_de_saida) == recuperacao_de_senha.MAX_PEDIDOS_POR_HORA


@pytest.mark.anyio
async def test_link_nao_obedece_ao_cabecalho_host(anon_client, conta_com_email, caixa_de_saida):
    res = await anon_client.post(
        PEDIR,
        json={"identifier": RESEARCHER_USERNAME},
        headers={"Host": "site-do-atacante.exemplo", "X-Forwarded-Host": "site-do-atacante.exemplo"},
    )
    assert res.status_code == 202
    mensagem = caixa_de_saida[-1]
    assert f"{BASE_CONFIGURADA}/app/#/redefinir-senha/" in mensagem["texto"]
    assert "atacante" not in mensagem["texto"] and "atacante" not in mensagem["html"]


def test_rotas_de_recuperacao_tem_cota_propria_por_origem():
    for sufixo in ("request", "verify", "confirm"):
        assert _familia_da_rota(f"/api/v1/auth/password-reset/{sufixo}", "POST") == "recuperacao"
    # E o login segue na cota dele, sem disputar com a recuperação.
    assert _familia_da_rota("/api/v1/auth/login", "POST") == "auth"
