import type { VercelConfig } from '@vercel/config/v1'

// Native Flask app plus narrowly scoped TypeScript AI SDK functions.
// There is deliberately no origin proxy, secret header, or Git deployment disablement.
export const config: VercelConfig = {
  functions: {
    'app.py': {
      maxDuration: 60,
      excludeFiles: '{tests/**,deploy/**,scripts/**,uploads/**,**/__pycache__/**,**/*.pyc}',
    },
    'api/**/*.ts': { maxDuration: 60 },
  },
}
