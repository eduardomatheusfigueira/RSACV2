/**
 * "Esqueci minha senha" na tela de login — o que cada estado mostra.
 *
 * Renderização estática (`react-dom/server`): verifica a marcação inicial de
 * cada tela sem depender de um DOM simulado. O fluxo em si (token, e-mail,
 * sessões, bloqueio) é coberto no backend, em
 * `tests/test_security/test_recuperacao_de_senha.py`.
 */
import { describe, expect, it } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import { LoginPage } from './LoginPage'
import { PedidoDeRedefinicao, RedefinicaoComLink } from './RecuperacaoDeSenha'

const nada = () => undefined

describe('tela de login', () => {
  it('oferece o link "Esqueci minha senha"', () => {
    const html = renderToStaticMarkup(
      <MemoryRouter initialEntries={['/']}>
        <LoginPage />
      </MemoryRouter>
    )
    expect(html).toContain('Esqueci minha senha')
  })

  it('abre a troca de senha quando chega pelo link do e-mail', () => {
    const html = renderToStaticMarkup(
      <MemoryRouter initialEntries={['/redefinir-senha/abcdefghijklmnopqrstuvwxyz0123456789ABCDEFG']}>
        <LoginPage />
      </MemoryRouter>
    )
    expect(html).toContain('Criar nova senha')
    expect(html).toContain('Conferindo o link')
    // As abas de login somem: o cartão é só da troca de senha.
    expect(html).not.toContain('Já sou cadastrado')
  })
})

describe('pedido de redefinição', () => {
  it('com e-mail configurado, pede usuário ou e-mail', () => {
    const html = renderToStaticMarkup(<PedidoDeRedefinicao emailHabilitado onVoltar={nada} />)
    expect(html).toContain('Enviar link de redefinição')
    expect(html).toContain('Usuário ou e-mail')
  })

  it('sem e-mail na instalação de mesa, orienta a procurar o administrador ou o terminal', () => {
    const html = renderToStaticMarkup(
      <PedidoDeRedefinicao emailHabilitado={false} perfil="desktop" onVoltar={nada} />
    )
    expect(html).toContain('Recuperação por e-mail indisponível')
    expect(html).toContain('Configurações → Usuários')
    expect(html).toContain('python -m app.cli reset-password')
    expect(html).not.toContain('Enviar link de redefinição')
  })

  it('sem e-mail no servidor, não manda ninguém para o terminal', () => {
    const html = renderToStaticMarkup(
      <PedidoDeRedefinicao emailHabilitado={false} perfil="server" onVoltar={nada} />
    )
    expect(html).toContain('Configurações → Usuários')
    expect(html).not.toContain('python -m app.cli')
  })
})

describe('troca com o link', () => {
  it('confere o link antes de pedir a senha nova', () => {
    const html = renderToStaticMarkup(
      <RedefinicaoComLink token={"x".repeat(43)} onConcluir={nada} onPedirOutro={nada} />
    )
    expect(html).toContain('Conferindo o link')
    expect(html).not.toContain('Salvar nova senha')
  })
})
