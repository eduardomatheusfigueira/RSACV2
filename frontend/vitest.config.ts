/**
 * Configuração do Vitest.
 *
 * Só o alias `@` — o mesmo de `vite.config.web.ts` —, para que testes de
 * componente possam importar módulos que usam `@/…` sem depender da
 * configuração do Electron.
 */
import { resolve } from 'path'
import { defineConfig } from 'vitest/config'

export default defineConfig({
  resolve: {
    alias: {
      '@': resolve(__dirname, 'src'),
    },
  },
})
