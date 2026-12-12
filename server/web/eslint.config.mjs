import pluginVue from 'eslint-plugin-vue'
import eslintComments from '@eslint-community/eslint-plugin-eslint-comments'
import eslintConfigPrettier from 'eslint-config-prettier/flat'
import boundaries from 'eslint-plugin-boundaries'
import importX from 'eslint-plugin-import-x'
import jsdoc from 'eslint-plugin-jsdoc'
import tsdoc from 'eslint-plugin-tsdoc'
import globals from 'globals'
import tseslint from 'typescript-eslint'

export default tseslint.config(
  { ignores: ['dist/**', 'node_modules/**', 'src/api/schema.d.ts'] },
  {
    linterOptions: {
      // 失效的禁用指令与不改变配置的行内配置一律报错：留着它们会掩盖后续回归。
      reportUnusedDisableDirectives: 'error',
      reportUnusedInlineConfigs: 'error',
    },
  },
  ...tseslint.configs.recommended,
  ...pluginVue.configs['flat/recommended'],
  {
    files: ['**/*.vue'],
    languageOptions: {
      parserOptions: { parser: tseslint.parser },
    },
  },
  {
    languageOptions: {
      globals: { ...globals.browser },
    },
  },
  {
    files: ['**/*.ts', '**/*.vue'],
    rules: {
      // 类型、枚举与类统一 PascalCase；变量与函数按 JavaScript 通行写法。
      // 对象属性与类型成员由契约决定（OpenAPI 字段为 snake_case），不在此约束。
      '@typescript-eslint/naming-convention': [
        'error',
        { selector: 'typeLike', format: ['PascalCase'] },
        { selector: 'variable', format: ['camelCase', 'UPPER_CASE', 'PascalCase'] },
        { selector: 'function', format: ['camelCase', 'PascalCase'] },
      ],
      // 模板中的组件名与 SFC 文件名一致，避免同一组件出现两种写法。
      'vue/component-name-in-template-casing': [
        'error',
        'PascalCase',
        { registeredComponentsOnly: true },
      ],
    },
  },
  {
    files: ['**/*.ts', '**/*.vue'],
    plugins: {
      jsdoc,
      tsdoc,
      '@eslint-community/eslint-comments': eslintComments,
    },
    rules: {
      // 待办词出现在注释里即视为未完成工作，不留在主分支。
      'no-warning-comments': ['error', { terms: ['todo', 'fixme', 'xxx'], location: 'anywhere' }],
      // 顶层导出必须有文档；非导出符号不强制，避免为显而易见的内部函数补空话。
      // 纯类型别名由 api/types.ts 的文件头与分组注释覆盖：唯一来源是生成的 schema，不逐条重复。
      'jsdoc/require-jsdoc': [
        'error',
        {
          publicOnly: true,
          require: { FunctionDeclaration: true, ClassDeclaration: true },
          contexts: [
            'ExportNamedDeclaration > VariableDeclaration > VariableDeclarator > ArrowFunctionExpression',
            'ExportNamedDeclaration > TSInterfaceDeclaration',
            'ExportNamedDeclaration > TSEnumDeclaration',
          ],
        },
      ],
      // TypeScript 已表达类型，JSDoc 不再重复；参数与返回说明只在补充信息时出现。
      'jsdoc/no-types': 'error',
      'jsdoc/check-param-names': 'error',
      'jsdoc/check-alignment': 'error',
      'jsdoc/require-description': 'error',
      'jsdoc/require-param-description': 'error',
      'jsdoc/require-returns-description': 'error',
      // TSDoc 语法由官方解析器校验，标签名不与 jsdoc 默认表混用。
      'tsdoc/syntax': 'error',
      // 禁用指令必须写明理由；禁止不带规则名的整段禁用。
      '@eslint-community/eslint-comments/require-description': 'error',
      '@eslint-community/eslint-comments/no-unlimited-disable': 'error',
    },
  },
  {
    plugins: { boundaries, 'import-x': importX },
    settings: {
      // 路径别名由 TypeScript 配置解析；未解析的别名会被当作外部模块，边界规则即失效。
      'import-x/resolver': {
        typescript: { project: './tsconfig.app.json' },
      },
      'boundaries/elements': [
        { type: 'api', pattern: 'src/api' },
        { type: 'shared', pattern: 'src/shared' },
        { type: 'stores', pattern: 'src/stores' },
        { type: 'composables', pattern: 'src/composables' },
        { type: 'components', pattern: 'src/components' },
        { type: 'features', pattern: 'src/features/*' },
        { type: 'router', pattern: 'src/router' },
      ],
      // feature 文案被 store 与全局组件消费；按文件类别放行，不放开整个 feature。
      'boundaries/files': [{ pattern: 'src/features/*/copy.ts', category: 'feature-copy' }],
    },
    rules: {
      // 导入卫生：同一模块不重复导入，模块图无环。
      'import-x/no-duplicates': 'error',
      'import-x/no-cycle': 'error',
      // 依赖方向：api/shared 是底层，stores 依赖两者，展示层依赖前三者；
      // shared 不依赖 stores/features，router 只做装配。
      'boundaries/dependencies': [
        'error',
        {
          default: 'disallow',
          policies: [
            { from: { element: { type: 'api' } }, allow: { to: { element: { type: 'api' } } } },
            {
              from: { element: { type: 'shared' } },
              allow: { to: { element: { types: ['api', 'shared'] } } },
            },
            {
              from: { element: { type: 'stores' } },
              allow: { to: { element: { types: ['api', 'shared', 'stores'] } } },
            },
            {
              from: { element: { type: 'stores' } },
              allow: { to: { file: { categories: 'feature-copy' } } },
            },
            {
              from: { element: { type: 'composables' } },
              allow: { to: { element: { types: ['api', 'shared', 'stores', 'composables'] } } },
            },
            {
              from: { element: { type: 'components' } },
              allow: {
                to: {
                  element: {
                    types: ['api', 'shared', 'stores', 'composables', 'components', 'router'],
                  },
                },
              },
            },
            {
              from: { element: { type: 'components' } },
              allow: { to: { file: { categories: 'feature-copy' } } },
            },
            {
              from: { element: { type: 'features' } },
              allow: {
                to: {
                  element: {
                    types: ['api', 'shared', 'stores', 'composables', 'components', 'features'],
                  },
                },
              },
            },
            {
              from: { element: { type: 'router' } },
              allow: {
                to: {
                  element: {
                    types: ['api', 'shared', 'stores', 'composables', 'components', 'features'],
                  },
                },
              },
            },
          ],
        },
      ],
    },
  },
  {
    // 测试可以进入任意层：它验证的是结果，不参与运行时依赖方向。
    files: ['**/*.test.ts'],
    rules: { 'boundaries/dependencies': 'off' },
  },
  eslintConfigPrettier,
)
