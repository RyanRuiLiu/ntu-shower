import type { Config } from 'stylelint'

export default {
  ignoreFiles: ['dist/**', 'node_modules/**'],
  rules: {
    'selector-max-id': 0,
    'declaration-property-value-disallowed-list': {
      '/.*/': ['/#[0-9a-fA-F]{3,8}/', '/rgba?\\(/'],
      'font-size': ['/^(?!.*var\\(--fs-)/'],
      'border-radius': ['/^(?=(?:(?!var\\(--radius).)*$)(?=(?:(?!\\b0\\b).)*$)/'],
      transition: ['/^(?!.*var\\(--t-)/'],
    },
  },
  overrides: [
    {
      files: ['**/tokens.css'],
      rules: {
        'declaration-property-value-disallowed-list': null,
      },
    },
    {
      files: ['**/*.vue'],
      customSyntax: 'postcss-html',
    },
  ],
} satisfies Config
