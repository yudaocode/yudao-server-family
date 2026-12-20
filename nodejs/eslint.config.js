// ESLint 配置：类型感知的 Promise 规则，以及 nodejs/AGENTS.md 第 3 节的目录依赖方向。
import js from '@eslint/js';
import tseslint from 'typescript-eslint';

/** 第 3 节：framework 不引用业务目录；infra 不引用 system；system 只能引用 infra/api。 */
const restrict = (regex, message) => ({
  'no-restricted-imports': ['error', { patterns: [{ regex, message }] }],
});

export default tseslint.config(
  { ignores: ['dist/', 'node_modules/', 'coverage/', 'test/excel-compat/out/', 'test/storage-candidates/out/'] },
  js.configs.recommended,
  ...tseslint.configs.recommended,
  {
    files: ['**/*.ts'],
    languageOptions: {
      parserOptions: { projectService: true, tsconfigRootDir: import.meta.dirname },
    },
    rules: {
      '@typescript-eslint/no-floating-promises': 'error',
      '@typescript-eslint/no-misused-promises': 'error',
      '@typescript-eslint/await-thenable': 'error',
      '@typescript-eslint/consistent-type-imports': ['error', { fixStyle: 'inline-type-imports' }],
      '@typescript-eslint/no-unused-vars': ['error', { argsIgnorePattern: '^_', varsIgnorePattern: '^_' }],
    },
  },
  {
    files: ['src/framework/**/*.ts'],
    rules: restrict('(^|/)(system|infra)/', 'framework 不能引用 system、infra（nodejs/AGENTS.md 第 3 节）'),
  },
  {
    files: ['src/infra/**/*.ts'],
    rules: restrict('(^|/)system/', 'infra 不能引用 system（nodejs/AGENTS.md 第 3 节）'),
  },
  {
    files: ['src/system/**/*.ts'],
    rules: restrict('(^|/)infra/(?!api/)', 'system 只能引用 infra/api（nodejs/AGENTS.md 第 3 节）'),
  },
  {
    files: ['eslint.config.js'],
    ...tseslint.configs.disableTypeChecked,
  },
  {
    // 仓内生成器：scripts/gen-apilog-routes.mjs
    files: ['scripts/**/*.mjs'],
    languageOptions: {
      globals: { console: 'readonly', process: 'readonly', URL: 'readonly' },
    },
  },
  {
    // Excel 选型兼容性测试：独立 package.json 的 Node 脚本
    files: ['test/excel-compat/**/*.mjs'],
    languageOptions: {
      globals: { Buffer: 'readonly', console: 'readonly', process: 'readonly', structuredClone: 'readonly', URL: 'readonly' },
    },
  },
  {
    // 外置存储客户端候选测试：独立 package.json 的 Node 脚本
    files: ['test/storage-candidates/**/*.mjs'],
    languageOptions: {
      globals: {
        Buffer: 'readonly',
        clearTimeout: 'readonly',
        console: 'readonly',
        fetch: 'readonly',
        performance: 'readonly',
        process: 'readonly',
        setTimeout: 'readonly',
        URL: 'readonly',
      },
    },
  },
);
