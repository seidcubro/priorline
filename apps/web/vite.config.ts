/**
 * Vite build configuration for the web app.
 */

import { defineConfig, loadEnv } from 'vite'
import react from '@vitejs/plugin-react'
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'

// One HTML file per page, each with its own title, description and address.
//
// Every route was served the home page's head, and only a crawler that runs
// the script ever saw the real one. Google does. Bing, DuckDuckGo and every
// link preview do not, so to them the record and the projections were the home
// page eight times over. The words come from src/lib/pages.json, the same file
// the app reads, and the build stops if index.html no longer holds what this
// replaces.
function routePages(site: string) {
  return {
    name: 'route-pages',
    apply: 'build' as const,
    closeBundle() {
      const html = readFileSync('dist/index.html', 'utf8')
      const pages: Record<string, { title: string; description: string }> =
        JSON.parse(readFileSync('src/lib/pages.json', 'utf8'))
      const esc = (v: string) => v.replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;')
      const home = pages['/']
      const description = /content="([^"]*)"/.exec(html.slice(html.indexOf('name="description"')))![1]
      for (const [path, m] of Object.entries(pages)) {
        if (path === '/') continue
        const swap = (from: string, to: string, n: number, s: string) => {
          if (s.split(from).length - 1 !== n) throw new Error(`route-pages: expected ${n} of ${from}`)
          return s.split(from).join(to)
        }
        let out = swap(`<title>${home.title}</title>`, `<title>${esc(m.title)}</title>`, 1, html)
        out = swap(`content="${home.title}"`, `content="${esc(m.title)}"`, 2, out)
        out = swap(`content="${description}"`, `content="${esc(m.description)}"`, 3, out)
        out = swap(`rel="canonical" href="${site}/"`, `rel="canonical" href="${site}${path}"`, 1, out)
        out = swap(`property="og:url" content="${site}/"`, `property="og:url" content="${site}${path}"`, 1, out)
        mkdirSync(`dist${path}`, { recursive: true })
        writeFileSync(`dist${path}/index.html`, out)
      }
    },
  }
}

export default defineConfig(({ command, mode }) => {
  // Refuse to build for production without an API base.
  //
  // src/api.ts falls back to http://localhost:8000 when VITE_API_BASE is
  // missing, which is right for local work and silently fatal anywhere else: a
  // forgotten variable on Vercel produces a site that builds, deploys and looks
  // correct, while the browser blocks every request from an https page to
  // http://localhost and reports nothing a user could act on.
  //
  // Failing the build says which variable is missing, in the deploy log, before
  // anybody sees the broken version.
  if (command === 'build' && mode === 'production') {
    const env = loadEnv(mode, process.cwd(), 'VITE_')
    if (!env.VITE_API_BASE) {
      throw new Error(
        'VITE_API_BASE is not set. Set it to the deployed API, for example ' +
        'https://api.priorline.io/api/v1, in the Vercel project settings. It ' +
        'is read at build time, so changing it needs a redeploy.'
      )
    }
    // Same reasoning, different symptom. index.html builds the Open Graph and
    // canonical tags out of this, and a crawler cannot resolve a relative
    // image, so a missing value means every shared link renders as a bare URL
    // with no title card. Vite would leave the placeholder in the markup and
    // only warn, which nobody reads in a deploy log.
    if (!env.VITE_SITE_URL) {
      throw new Error(
        'VITE_SITE_URL is not set. Set it to the site origin with no trailing ' +
        'slash, for example https://priorline.io, in the Vercel project ' +
        'settings. It is read at build time, so changing it needs a redeploy.'
      )
    }
  }

  return {
    plugins: [react(), routePages((loadEnv(mode, process.cwd(), 'VITE_').VITE_SITE_URL ?? '').replace(/\/$/, ''))],
    server: {
      proxy: {
        '/api': {
          target: 'http://localhost:8000',
          changeOrigin: true,
          rewrite: (path) => path.replace(/^\/api/, ''),
        },
      },
    },
  }
})
