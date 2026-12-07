#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""
Revsist — Recuperação de senha pela tela de login ("Esqueci minha senha").

Até aqui a única saída para quem esquecia a senha era o administrador — pela
aba de usuários — ou o terminal (`python -m app.cli reset-password`). Este
módulo dá à própria pessoa um caminho, sob quatro regras:

  * **não é oráculo.** O pedido responde igual exista a conta ou não, tenha
    ela e-mail ou não; quem sonda nomes de usuário não aprende nada.
  * **o token é como o da sessão.** 256 bits, vai por e-mail uma vez, e o
    banco guarda só o SHA-256. Vale por `VALIDADE_MINUTOS`, serve uma vez, e
    um pedido novo invalida os anteriores.
  * **redefinir é recomeçar.** A troca derruba todas as sessões abertas — se
    o motivo foi suspeita de acesso indevido, mantê-las anularia o gesto — e
    limpa o bloqueio por tentativas de login, que é justamente o estado em que
    quem esqueceu a senha costuma chegar.
  * **o link nunca vem do cabeçalho `Host`.** Montá-lo a partir da requisição
    deixaria um atacante pedir a redefinição da conta alheia com `Host:
    site-dele` e receber o token quando a vítima clicasse. O endereço vem da
    configuração.

Sem SMTP configurado não há como provar posse da conta à distância; nesse caso
a tela de login diz a quem recorrer (um `owner`, ou o terminal) e nenhum token
é emitido.
"""

from __future__ import annotations

import html
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.config import settings
from app.infrastructure.persistence.models import (
    PasswordResetTokenModel,
    UserModel,
    as_utc,
)
from app.security.passwords import hash_password
from app.security.provisioning import senha_inutilizavel
from app.security.sessions import (
    generate_token,
    hash_token,
    limpar_tentativas_falhas,
    revoke_all_sessions,
)
from app.services import email_service

logger = logging.getLogger(__name__)

# Curto o bastante para um link esquecido na caixa de entrada não servir de
# porta dias depois; longo o bastante para o e-mail chegar e ser lido.
VALIDADE_MINUTOS = 30

# Teto de pedidos por conta numa hora. O limite por origem do middleware
# protege o servidor; este protege a **caixa de entrada** da pessoa, que de
# outro modo poderia ser inundada por quem souber o nome de usuário dela.
MAX_PEDIDOS_POR_HORA = 3

# Pedidos usados ou vencidos ficam um dia — o suficiente para a contagem acima
# e para diagnosticar um "o link não funcionou" — e depois somem.
RETENCAO_HORAS = 24

MENSAGEM_DO_PEDIDO = (
    "Se houver uma conta com esse usuário ou e-mail, e ela tiver um e-mail "
    f"cadastrado, enviamos um link para criar uma nova senha. O link vale por "
    f"{VALIDADE_MINUTOS} minutos e só pode ser usado uma vez."
)

MENSAGEM_SEM_EMAIL = (
    "Esta instalação não tem envio de e-mail configurado, então a senha não "
    "pode ser recuperada por aqui. Peça a um administrador (owner) que a "
    "redefina em Configurações → Usuários."
)


class TokenDeRedefinicaoInvalido(Exception):
    """O link não existe, já foi usado, venceu, ou a conta foi desativada."""


@dataclass(frozen=True)
class LinkEmitido:
    """O que é preciso para avisar a pessoa — calculado dentro da transação."""

    username: str
    email: str
    link: str


def _agora() -> datetime:
    return datetime.now(timezone.utc)


def envio_disponivel() -> bool:
    """A recuperação por e-mail está ligada nesta instalação?"""
    return email_service.email_configurado()


def _base_do_link() -> str:
    """
    Endereço que vai no e-mail. Nunca derivado da requisição (ver docstring).

    Com `RSAC_PUBLIC_BASE_URL` definido, é ele. Sem ele, no perfil de mesa o
    serviço só atende a própria máquina, e o endereço local é o certo; no
    servidor, cai no domínio público padrão, como os links de convite.
    """
    configurado = (settings.public_base_url or "").strip().rstrip("/")
    if configurado:
        return configurado
    if not settings.is_server_profile:
        return f"http://127.0.0.1:{settings.port}"
    from app.services.convite_mensagens import _base_publica

    return _base_publica()


def montar_link(token: str) -> str:
    # O token vai no fragmento (`#`), não na query: o fragmento não é enviado
    # ao servidor ao abrir a página, então não aparece em log de acesso, de
    # proxy nem no `Referer`.
    return f"{_base_do_link()}/app/#/redefinir-senha/{token}"


# ── Pedido ────────────────────────────────────────────────────────────

def _contas_do_identificador(db: Session, identificador: str) -> list[UserModel]:
    """
    Contas que o identificador aponta — por nome de usuário ou por e-mail.

    E-mail não é único no cadastro (duas contas de uma mesma pessoa, por
    exemplo); cada uma recebe o seu próprio link, com o nome de usuário no
    corpo, para a pessoa saber qual está redefinindo.
    """
    valor = (identificador or "").strip()
    if not valor:
        return []

    if "@" in valor:
        candidatas = (
            db.query(UserModel)
            .filter(func.lower(UserModel.email) == valor.lower())
            .all()
        )
    else:
        candidatas = db.query(UserModel).filter(UserModel.username == valor).all()

    # Conta de Google sem senha local não tem o que redefinir aqui: quem entra
    # com Google recupera o acesso no Google. A conta precisa estar ativa —
    # reativar é decisão do administrador — e ter para onde mandar o link.
    return [
        u
        for u in candidatas
        if u.is_active
        and (u.email or "").strip()
        and not (u.google_sub and senha_inutilizavel(u.password_hash))
    ]


def _expurgar(db: Session, agora: datetime) -> None:
    limite = agora - timedelta(hours=RETENCAO_HORAS)
    db.query(PasswordResetTokenModel).filter(
        PasswordResetTokenModel.created_at < limite
    ).delete(synchronize_session=False)


def _emitir_para(db: Session, user: UserModel, client_host: str, agora: datetime) -> Optional[str]:
    """Cria o token da conta, ou `None` se ela já atingiu o teto da hora."""
    recentes = (
        db.query(PasswordResetTokenModel)
        .filter(
            PasswordResetTokenModel.user_id == user.id,
            PasswordResetTokenModel.created_at >= agora - timedelta(hours=1),
        )
        .count()
    )
    if recentes >= MAX_PEDIDOS_POR_HORA:
        return None

    # Só o link mais recente vale: um e-mail antigo esquecido na caixa de
    # entrada não pode continuar sendo uma porta aberta.
    db.query(PasswordResetTokenModel).filter(
        PasswordResetTokenModel.user_id == user.id,
        PasswordResetTokenModel.used_at.is_(None),
    ).update({PasswordResetTokenModel.used_at: agora}, synchronize_session=False)

    token = generate_token()
    db.add(
        PasswordResetTokenModel(
            user_id=user.id,
            token_hash=hash_token(token),
            created_at=agora,
            expires_at=agora + timedelta(minutes=VALIDADE_MINUTOS),
            client_host=(client_host or "")[:64],
        )
    )
    return token


def solicitar(db: Session, identificador: str, client_host: str = "") -> list[LinkEmitido]:
    """
    Registra o pedido e devolve os links a enviar (possivelmente nenhum).

    Quem chama não deve expor o resultado: a resposta HTTP é a mesma com lista
    vazia ou cheia. Sem e-mail configurado não emite nada — um token que não
    pode ser entregue só ocuparia o teto de pedidos da conta.
    """
    if not envio_disponivel():
        return []

    agora = _agora()
    _expurgar(db, agora)

    emitidos: list[LinkEmitido] = []
    for user in _contas_do_identificador(db, identificador):
        token = _emitir_para(db, user, client_host, agora)
        if token is None:
            logger.warning(
                "[Senha] Teto de pedidos de redefinição atingido para a conta %s.", user.id
            )
            continue
        emitidos.append(
            LinkEmitido(username=user.username, email=user.email.strip(), link=montar_link(token))
        )
    db.commit()

    if emitidos:
        logger.info("[Senha] %d link(s) de redefinição emitido(s).", len(emitidos))
    return emitidos


def _texto(username: str, link: str) -> str:
    return (
        "Olá,\n\n"
        f"Recebemos um pedido para criar uma nova senha para a conta “{username}” "
        "no Revsist.\n\n"
        f"Para continuar, abra o link abaixo (vale por {VALIDADE_MINUTOS} minutos "
        "e só pode ser usado uma vez):\n\n"
        f"{link}\n\n"
        "Ao definir a nova senha, todas as sessões abertas da conta serão "
        "encerradas.\n\n"
        "Se não foi você quem pediu, ignore esta mensagem: sua senha atual "
        "continua valendo e nada foi alterado.\n\n"
        "— Revsist\n"
    )


def _html(username: str, link: str) -> str:
    u = html.escape(username)
    href = html.escape(link, quote=True)
    return f"""\
<!doctype html>
<html lang="pt-BR"><body style="font-family:Arial,Helvetica,sans-serif;color:#1f2937;line-height:1.5">
<p>Olá,</p>
<p>Recebemos um pedido para criar uma nova senha para a conta <strong>{u}</strong> no Revsist.</p>
<p><a href="{href}" style="display:inline-block;padding:10px 18px;background:#1d4ed8;color:#ffffff;text-decoration:none;border-radius:6px">Criar nova senha</a></p>
<p style="font-size:13px;color:#4b5563">O link vale por {VALIDADE_MINUTOS} minutos e só pode ser usado uma vez.
Se o botão não funcionar, copie este endereço no navegador:<br><span style="word-break:break-all">{href}</span></p>
<p style="font-size:13px;color:#4b5563">Ao definir a nova senha, todas as sessões abertas da conta serão encerradas.
Se não foi você quem pediu, ignore esta mensagem: sua senha atual continua valendo.</p>
<p>— Revsist</p>
</body></html>
"""


def enviar_links(emitidos: list[LinkEmitido]) -> None:
    """
    Entrega os e-mails. Roda em segundo plano, depois da resposta.

    Em segundo plano por dois motivos: quem pede não espera o servidor de
    e-mail, e o tempo de resposta não denuncia se havia conta para avisar.
    """
    for item in emitidos:
        resultado = email_service.enviar(
            destinatario=item.email,
            assunto="Revsist — criar uma nova senha",
            texto=_texto(item.username, item.link),
            html=_html(item.username, item.link),
        )
        if not resultado.enviado:
            logger.error("[Senha] E-mail de redefinição não entregue: %s", resultado.detalhe)


# ── Confirmação ───────────────────────────────────────────────────────

def _token_valido(db: Session, token: str, agora: datetime) -> PasswordResetTokenModel:
    if not token or len(token) > 200:
        raise TokenDeRedefinicaoInvalido()
    registro = (
        db.query(PasswordResetTokenModel)
        .filter(PasswordResetTokenModel.token_hash == hash_token(token))
        .first()
    )
    if (
        registro is None
        or registro.used_at is not None
        or as_utc(registro.expires_at) <= agora
    ):
        raise TokenDeRedefinicaoInvalido()
    return registro


def verificar(db: Session, token: str) -> None:
    """Levanta `TokenDeRedefinicaoInvalido` se o link não serve mais."""
    agora = _agora()
    registro = _token_valido(db, token, agora)
    user = db.query(UserModel).filter(UserModel.id == registro.user_id).first()
    if not user or not user.is_active:
        raise TokenDeRedefinicaoInvalido()


def redefinir(db: Session, token: str, nova_senha: str) -> UserModel:
    """
    Troca a senha da conta dona do token.

    A política de senha é verificada **antes** de consumir o token: uma senha
    curta demais devolve o erro e o link continua valendo para a próxima
    tentativa, em vez de obrigar a pessoa a pedir outro e-mail.

    Levanta `TokenDeRedefinicaoInvalido` ou `PasswordPolicyError`.
    """
    agora = _agora()
    registro = _token_valido(db, token, agora)
    user = db.query(UserModel).filter(UserModel.id == registro.user_id).first()
    if not user or not user.is_active:
        raise TokenDeRedefinicaoInvalido()

    novo_hash = hash_password(nova_senha)  # PasswordPolicyError sobe daqui

    user.password_hash = novo_hash
    # Consome este e qualquer outro ainda aberto da conta.
    db.query(PasswordResetTokenModel).filter(
        PasswordResetTokenModel.user_id == user.id,
        PasswordResetTokenModel.used_at.is_(None),
    ).update({PasswordResetTokenModel.used_at: agora}, synchronize_session=False)
    db.commit()

    revoke_all_sessions(db, user.id)
    limpar_tentativas_falhas(db, user.username)
    logger.info("[Senha] Senha redefinida pelo link de recuperação: %s", user.username)
    return user
