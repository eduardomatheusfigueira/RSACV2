/**
 * Revsist — "Esqueci minha senha"
 *
 * Duas telas que moram dentro do cartão de login:
 *
 *  - `PedidoDeRedefinicao`: a pessoa informa usuário ou e-mail e recebe o link
 *    por e-mail. A confirmação é a mesma exista a conta ou não — o formulário
 *    não pode servir para descobrir quem tem conta. Sem envio de e-mail na
 *    instalação, a tela diz a quem recorrer em vez de fingir que mandou algo.
 *  - `RedefinicaoComLink`: aberta pelo link do e-mail
 *    (`/app/#/redefinir-senha/TOKEN`). Confere o link antes de pedir a senha,
 *    para não deixar ninguém digitar duas vezes uma senha que seria recusada
 *    por link vencido.
 */

import { useEffect, useRef, useState } from 'react'
import { AlertCircle, ArrowLeft, CheckCircle2, KeyRound, Mail, Send, ShieldCheck, User } from 'lucide-react'
import { Button, FormGroup, Input } from '@/components/ui'
import { api } from '@/api/client'

const TAMANHO_MINIMO = 12

function Erro({ mensagem }: { mensagem: string | null }): JSX.Element | null {
  if (!mensagem) return null
  return (
    <div className="login-alert login-alert--error" role="alert">
      <AlertCircle size={16} />
      <span>{mensagem}</span>
    </div>
  )
}

/** Orientação para instalações sem SMTP: a senha só muda por quem administra. */
function SemEnvioDeEmail({ perfil }: { perfil?: string }): JSX.Element {
  return (
    <div className="login-alert login-alert--info" role="status">
      <ShieldCheck size={18} />
      <div>
        <strong>Recuperação por e-mail indisponível nesta instalação</strong>
        <p>
          Peça a um administrador (owner) que redefina sua senha em{' '}
          <strong>Configurações → Usuários</strong>.
        </p>
        {perfil !== 'server' && (
          <p>
            Se você administra esta instalação de mesa, abra um terminal na pasta{' '}
            <strong>backend</strong> do Revsist e rode:
            <code>python -m app.cli reset-password SEU_USUARIO</code>
            A senha nova é mostrada uma única vez, e o bloqueio por tentativas é liberado.
          </p>
        )}
      </div>
    </div>
  )
}

interface PedidoProps {
  emailHabilitado: boolean
  perfil?: string
  usuarioInicial?: string
  onVoltar: () => void
}

export function PedidoDeRedefinicao({
  emailHabilitado,
  perfil,
  usuarioInicial = '',
  onVoltar,
}: PedidoProps): JSX.Element {
  const [identificador, setIdentificador] = useState(usuarioInicial)
  const [enviando, setEnviando] = useState(false)
  const [resposta, setResposta] = useState<string | null>(null)
  const [semEmail, setSemEmail] = useState(!emailHabilitado)
  const [erro, setErro] = useState<string | null>(null)
  const campoRef = useRef<HTMLInputElement>(null)

  useEffect(() => {
    campoRef.current?.focus()
  }, [])

  useEffect(() => {
    setSemEmail(!emailHabilitado)
  }, [emailHabilitado])

  const enviar = async (e: React.FormEvent) => {
    e.preventDefault()
    setErro(null)
    if (!identificador.trim()) {
      setErro('Informe seu nome de usuário ou o e-mail da conta.')
      return
    }
    setEnviando(true)
    try {
      const res = await api.requestPasswordReset(identificador.trim())
      if (!res.email_delivery_enabled) {
        setSemEmail(true)
      } else {
        setResposta(res.message)
      }
    } catch (err: any) {
      setErro(err?.message || 'Não foi possível enviar o pedido. Tente novamente em instantes.')
    } finally {
      setEnviando(false)
    }
  }

  const voltar = (
    <Button type="button" variant="secondary" size="md" leftIcon={<ArrowLeft size={15} />} onClick={onVoltar}>
      Voltar ao acesso
    </Button>
  )

  if (semEmail) {
    return (
      <div className="login-form">
        <SemEnvioDeEmail perfil={perfil} />
        {voltar}
      </div>
    )
  }

  if (resposta) {
    return (
      <div className="request-sent-box" role="status">
        <Mail size={34} className="request-sent-icon" />
        <h2 className="request-sent-title">Confira seu e-mail</h2>
        <p className="request-sent-text">{resposta}</p>
        <p className="request-sent-text request-sent-text--muted">
          Não chegou em alguns minutos? Veja a caixa de spam ou peça a um administrador que
          redefina sua senha.
        </p>
        {voltar}
      </div>
    )
  }

  return (
    <form className="login-form" onSubmit={enviar}>
      <div className="invite-intro">
        <p>
          Informe seu nome de usuário ou o e-mail cadastrado. Enviaremos um link para você criar
          uma nova senha.
        </p>
      </div>

      <Erro mensagem={erro} />

      <FormGroup label="Usuário ou e-mail" htmlFor="recuperar-identificador">
        <Input
          id="recuperar-identificador"
          ref={campoRef}
          value={identificador}
          onChange={(e) => setIdentificador(e.target.value)}
          autoComplete="username"
          placeholder="seu_usuario ou voce@instituicao.br"
          leftIcon={<User size={15} />}
          disabled={enviando}
        />
      </FormGroup>

      <Button
        type="submit"
        variant="primary"
        size="lg"
        loading={enviando}
        leftIcon={<Send size={16} />}
        className="login-submit"
      >
        {enviando ? 'Enviando…' : 'Enviar link de redefinição'}
      </Button>
      <button type="button" className="login-link-btn" onClick={onVoltar}>
        Lembrei a senha — voltar ao acesso
      </button>
    </form>
  )
}

interface RedefinicaoProps {
  token: string
  onConcluir: (username: string) => void
  onPedirOutro: () => void
}

export function RedefinicaoComLink({ token, onConcluir, onPedirOutro }: RedefinicaoProps): JSX.Element {
  const [conferindo, setConferindo] = useState(true)
  const [linkInvalido, setLinkInvalido] = useState<string | null>(null)
  const [senha, setSenha] = useState('')
  const [confirmacao, setConfirmacao] = useState('')
  const [salvando, setSalvando] = useState(false)
  const [erro, setErro] = useState<string | null>(null)
  const senhaRef = useRef<HTMLInputElement>(null)

  useEffect(() => {
    let cancelado = false
    setConferindo(true)
    api
      .verifyPasswordResetToken(token)
      .then(() => {
        if (!cancelado) setLinkInvalido(null)
      })
      .catch((err: any) => {
        if (!cancelado) setLinkInvalido(err?.message || 'Este link de redefinição não é mais válido.')
      })
      .finally(() => {
        if (!cancelado) setConferindo(false)
      })
    return () => {
      cancelado = true
    }
  }, [token])

  useEffect(() => {
    if (!conferindo && !linkInvalido) senhaRef.current?.focus()
  }, [conferindo, linkInvalido])

  const salvar = async (e: React.FormEvent) => {
    e.preventDefault()
    setErro(null)
    if (senha.length < TAMANHO_MINIMO) {
      setErro(`A senha precisa ter ao menos ${TAMANHO_MINIMO} caracteres.`)
      return
    }
    if (senha !== confirmacao) {
      setErro('As senhas digitadas não conferem.')
      return
    }
    setSalvando(true)
    try {
      const res = await api.confirmPasswordReset(token, senha)
      setSenha('')
      setConfirmacao('')
      onConcluir(res.username)
    } catch (err: any) {
      setErro(err?.message || 'Não foi possível redefinir a senha.')
    } finally {
      setSalvando(false)
    }
  }

  if (conferindo) {
    return (
      <div className="login-form" role="status">
        <p className="request-sent-text">Conferindo o link…</p>
      </div>
    )
  }

  if (linkInvalido) {
    return (
      <div className="login-form">
        <Erro mensagem={linkInvalido} />
        <Button type="button" variant="primary" size="md" leftIcon={<Mail size={15} />} onClick={onPedirOutro}>
          Pedir um novo link
        </Button>
      </div>
    )
  }

  return (
    <form className="login-form" onSubmit={salvar}>
      <div className="invite-intro">
        <p>
          Crie uma nova senha com ao menos {TAMANHO_MINIMO} caracteres. Ao salvar, todas as sessões
          abertas da conta serão encerradas.
        </p>
      </div>

      <Erro mensagem={erro} />

      <FormGroup label="Nova senha" htmlFor="nova-senha">
        <Input
          id="nova-senha"
          ref={senhaRef}
          type="password"
          value={senha}
          onChange={(e) => setSenha(e.target.value)}
          autoComplete="new-password"
          placeholder="••••••••••••"
          leftIcon={<KeyRound size={15} />}
          disabled={salvando}
        />
      </FormGroup>

      <FormGroup label="Repita a nova senha" htmlFor="nova-senha-confirmacao">
        <Input
          id="nova-senha-confirmacao"
          type="password"
          value={confirmacao}
          onChange={(e) => setConfirmacao(e.target.value)}
          autoComplete="new-password"
          placeholder="••••••••••••"
          leftIcon={<KeyRound size={15} />}
          disabled={salvando}
        />
      </FormGroup>

      <Button
        type="submit"
        variant="primary"
        size="lg"
        loading={salvando}
        leftIcon={<CheckCircle2 size={16} />}
        className="login-submit"
      >
        {salvando ? 'Salvando…' : 'Salvar nova senha'}
      </Button>
    </form>
  )
}
