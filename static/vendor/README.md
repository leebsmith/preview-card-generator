# Vendored Alpine.js CSP build

- Package: `@alpinejs/csp`
- Version: `3.17.6`
- Source tarball: `https://registry.npmjs.org/@alpinejs/csp/-/csp-3.17.6.tgz`
- Tarball SHA-512 integrity:
  `sha512-QK16UCE0RKyjeq2adGJkXsnDJ86hMensjw93+BybnEgcUz4dMy+e0lhucWjCZpNoKqfiyUBqYHckwVMOCanNuQ==`
- Extracted file: `package/dist/cdn.min.js` → `alpine-csp.min.js`
- Extracted file SHA-256:
  `4f1fac7f289fcd8ef4d00f8d0d99a002afe0bcc98c8807bc585b0992bf7fc892`
- License: MIT (`LICENSE.md` from Alpine v3.17.6 in `alpine-csp.LICENSE`)

Vendored locally; no CDN and no `'unsafe-eval'`. Components use
`Alpine.data()` / `Alpine.store()` with CSP-safe directives only.
