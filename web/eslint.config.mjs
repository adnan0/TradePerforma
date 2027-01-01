import angular from 'angular-eslint';
import { defineConfig } from 'eslint/config';
import tseslint from 'typescript-eslint';

/**
 * Clean Architecture: a layer knows only the layers inside it.
 *   domain  <-  application  <-  infrastructure, presentation  <-  app.config.ts connects them
 */
const layer = (folder, message, group, more = []) => ({
  files: [`src/app/${folder}/**/*.ts`],
  ignores: ['**/*.spec.ts'],
  rules: { 'no-restricted-imports': ['error', { patterns: [{ group, message }, ...more] }] },
});
const outside = ['**/app', '**/app.config'];

export default defineConfig(
  { ignores: ['dist', '.angular', 'playwright-report', 'test-results'] },
  {
    files: ['**/*.ts'],
    extends: [tseslint.configs.strict, tseslint.configs.stylistic, angular.configs.tsRecommended],
    processor: angular.processInlineTemplates,
    rules: {
      '@angular-eslint/component-selector': ['error', { type: 'element', prefix: 'tp', style: 'kebab-case' }],
      '@angular-eslint/directive-selector': ['error', { type: 'attribute', prefix: 'tp', style: 'camelCase' }],
      '@angular-eslint/prefer-signals': 'error',
      // `!` stands where a check just before it, or a regular expression, makes sure of the value
      '@typescript-eslint/no-non-null-assertion': 'off',
      '@typescript-eslint/no-extraneous-class': ['error', { allowWithDecorator: true }],
      'no-restricted-properties': [
        'error',
        { property: 'innerHTML', message: 'Text from the API is never used as HTML.' },
        { property: 'outerHTML', message: 'Text from the API is never used as HTML.' },
      ],
    },
  },
  { files: ['**/*.spec.ts'], rules: { 'no-restricted-properties': 'off' } },
  {
    files: ['**/*.html'],
    extends: [angular.configs.templateRecommended, angular.configs.templateAccessibility],
    rules: {
      // The rule knows native controls only. The label of `tp-...` fields stands inside them
      '@angular-eslint/template/label-has-associated-control': 'off',
      '@angular-eslint/template/no-inline-styles': ['error', { allowBindToStyle: true }],
    },
  },
  layer('domain', 'The domain has plain rules and imports nothing from outside.', ['@angular/*', 'rxjs', 'rxjs/*', '**/application/**', '**/infrastructure/**', '**/presentation/**', ...outside]),
  layer(
    'application',
    'The application knows the domain and its own ports. Of Angular it may use signals and injection only.',
    ['@angular/*', '!@angular/core', 'rxjs', 'rxjs/*', '**/infrastructure/**', '**/presentation/**', ...outside],
  ),
  layer('infrastructure', 'The infrastructure does not know the screens.', ['@angular/material', '@angular/material/*', '@angular/cdk', '@angular/cdk/*', '**/presentation/**', ...outside]),
  layer('presentation', 'The screens use the stores of the application, not the infrastructure.', ['@angular/common/http', '**/infrastructure/**', ...outside]),
);
