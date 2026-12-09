// ESLint for the plugin's code: the Google TypeScript Style Guide's rules,
// with type-aware checks. Prettier owns the layout.
import eslint from '@eslint/js';
import prettier from 'eslint-config-prettier';
import jsdoc from 'eslint-plugin-jsdoc';
import tseslint from 'typescript-eslint';

// The functions declared at a module's top level.
const TOP_LEVEL = [
  'Program > FunctionDeclaration',
  'Program > ExportNamedDeclaration > FunctionDeclaration',
];

export default tseslint.config(
  {ignores: ['*/.claude-plugin/types/', 'node_modules/']},
  eslint.configs.recommended,
  {
    files: ['**/*.ts', '**/*.tsx'],
    extends: [
      tseslint.configs.strictTypeChecked,
      tseslint.configs.stylisticTypeChecked,
      jsdoc.configs['flat/recommended-typescript-error'],
    ],
    languageOptions: {
      parserOptions: {
        projectService: true,
        tsconfigRootDir: import.meta.dirname,
      },
    },
    settings: {jsdoc: {tagNamePreference: {file: 'fileoverview'}}},
    rules: {
      eqeqeq: 'error',
      'prefer-const': 'error',
      'no-var': 'error',
      'no-restricted-syntax': [
        'error',
        {
          selector: 'ExportDefaultDeclaration',
          message: 'Use named exports (Google TypeScript Style Guide).',
        },
      ],
      '@typescript-eslint/array-type': ['error', {default: 'array-simple'}],
      '@typescript-eslint/consistent-type-imports': 'error',
      '@typescript-eslint/no-unused-vars': [
        'error',
        {ignoreRestSiblings: true},
      ],
      '@typescript-eslint/restrict-template-expressions': [
        'error',
        {allowNumber: true},
      ],
      // Every function of a module has a doc comment, with its parameters,
      // result and side effects. A one-line comment is enough for a function
      // nested in another, or an arrow function in a value.
      'jsdoc/require-jsdoc': [
        'error',
        {require: {FunctionDeclaration: false}, contexts: TOP_LEVEL},
      ],
      'jsdoc/require-param': ['error', {contexts: TOP_LEVEL}],
      'jsdoc/require-returns': ['error', {contexts: TOP_LEVEL}],
      'jsdoc/require-hyphen-before-param-description': 'error',
      'jsdoc/tag-lines': ['error', 'never', {startLines: 1}],
    },
  },
  {
    // As in the Python tests, a test's name says what it checks.
    files: ['*/tests/**'],
    extends: [jsdoc.configs['flat/recommended-typescript']],
    rules: {
      'jsdoc/require-jsdoc': 'off',
      'jsdoc/require-param': 'off',
      'jsdoc/require-param-description': 'off',
      'jsdoc/require-returns': 'off',
    },
  },
  {
    files: ['scripts/**'],
    languageOptions: {
      globals: {URL: 'readonly', console: 'readonly', process: 'readonly'},
    },
  },
  prettier,
);
