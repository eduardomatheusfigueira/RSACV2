#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Revsist — Schemas de Autenticação e Contas (doc 29 §29.3)."""

from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, Field


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1)


class LocalTokenRequest(BaseModel):
    """Troca do token local do perfil desktop por uma sessão."""

    token: str = Field(..., min_length=8, description="Conteúdo de <data_dir>/runtime_token")


class UserResponse(BaseModel):
    id: str
    username: str
    role: str
    is_active: bool
    email: Optional[str] = None
    full_name: str = ""
    phone: str = ""
    institution: str = ""
    academic_degree: str = ""
    is_studying: bool = False
    study_program: str = ""
    profession: str = ""
    research_area: str = ""
    auth_provider: str = "password"
    created_at: datetime
    last_login_at: Optional[datetime] = None


class UserAdminUpdateRequest(BaseModel):
    role: Optional[str] = Field(None, description="'researcher' ou 'owner'")
    is_active: Optional[bool] = None
    full_name: Optional[str] = Field(None, max_length=200)
    email: Optional[str] = Field(None, max_length=320)
    phone: Optional[str] = Field(None, max_length=50)
    institution: Optional[str] = Field(None, max_length=200)
    academic_degree: Optional[str] = Field(None, max_length=100)
    is_studying: Optional[bool] = None
    study_program: Optional[str] = Field(None, max_length=200)
    profession: Optional[str] = Field(None, max_length=100)
    research_area: Optional[str] = Field(None, max_length=200)


class UserAdminResetPasswordRequest(BaseModel):
    new_password: Optional[str] = Field(None, min_length=8, max_length=128)


class LoginResponse(BaseModel):
    """
    Resultado do login.

    O `access_token` acompanha o cookie porque o cliente hospedado em outra
    origem (Netlify, Vite em desenvolvimento) não recebe cookie `SameSite=Strict`.
    Quem é servido pelo próprio backend pode ignorá-lo e deixar o cookie
    trabalhar.
    """

    user: UserResponse
    access_token: str
    token_type: str = "bearer"
    expires_in_hours: int


class AuthStatusResponse(BaseModel):
    """
    Estado da autenticação — a única rota que responde antes do login.

    Serve ao cliente (mostrar tela de login ou entrar direto) e ao lançador de
    servidor, que se recusa a abrir o túnel se `authentication_enabled` for
    falso (§29.11.6).
    """

    authentication_enabled: bool
    deployment_profile: str
    has_accounts: bool
    local_token_accepted: bool
    # Sem isto a tela teria de adivinhar se mostra o botão do Google — e
    # mostrá-lo numa instalação sem credencial levaria a um 503 no clique.
    google_login_enabled: bool = False
    # A tela de login decide por isto o que oferece em "Esqueci minha senha":
    # o link por e-mail, ou a orientação de procurar um administrador.
    password_reset_email_enabled: bool = False
    authenticated: bool = False
    user: Optional[UserResponse] = None


class UserCreateRequest(BaseModel):
    username: str = Field(..., min_length=3, max_length=64, pattern=r"^[A-Za-z0-9._-]+$")
    password: Optional[str] = Field(
        default=None, description="Se omitida, o servidor sorteia uma e a devolve uma única vez"
    )
    role: str = Field(default="researcher", pattern=r"^(owner|researcher)$")
    full_name: Optional[str] = Field(default="", max_length=200)
    email: Optional[str] = Field(default=None, max_length=320)
    institution: Optional[str] = Field(default="", max_length=200)
    academic_degree: Optional[str] = Field(default="", max_length=100)


class UserCreatedResponse(BaseModel):
    user: UserResponse
    generated_password: Optional[str] = Field(
        default=None, description="Devolvida apenas na criação, e nunca mais"
    )


class PasswordResetRequest(BaseModel):
    """Pedido de "Esqueci minha senha": nome de usuário **ou** e-mail."""

    identifier: str = Field(..., min_length=1, max_length=320)


class PasswordResetRequestResponse(BaseModel):
    """
    Resposta do pedido — idêntica exista a conta ou não.

    `email_delivery_enabled` descreve a **instalação**, não a conta: diz se
    algum e-mail poderia ter saído, para a tela orientar quem está sem SMTP.
    """

    received: bool = True
    email_delivery_enabled: bool
    message: str


class PasswordResetTokenCheck(BaseModel):
    token: str = Field(..., min_length=8, max_length=200)


class PasswordResetConfirmRequest(BaseModel):
    token: str = Field(..., min_length=8, max_length=200)
    new_password: str = Field(..., min_length=1, max_length=256)


class PasswordChangeRequest(BaseModel):
    current_password: str
    new_password: str = Field(..., min_length=12)


class UserListResponse(BaseModel):
    items: List[UserResponse]
    total: int
