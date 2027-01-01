import { provideHttpClient, withInterceptors } from '@angular/common/http';
import { type ApplicationConfig, provideBrowserGlobalErrorListeners } from '@angular/core';
import { MAT_FORM_FIELD_DEFAULT_OPTIONS } from '@angular/material/form-field';
import { provideRouter, type Routes, TitleStrategy, withEnabledBlockingInitialNavigation } from '@angular/router';

import { Address, Download, Memory } from './application/ports/browser';
import { BlotterGateway, ImportGateway, OverviewGateway, PerformanceGateway, SessionGateway, TicketGateway } from './application/ports/gateways';
import { BrowserDownload, LocalMemory, RouterAddress } from './infrastructure/browser/browser';
import { ownHeader } from './infrastructure/http/api';
import {
  HttpBlotterGateway, HttpImportGateway, HttpOverviewGateway, HttpPerformanceGateway, HttpSessionGateway, HttpTicketGateway,
} from './infrastructure/http/gateways';
import { PageTitle } from './presentation/pages/page-title';
import { provideIcons } from './presentation/parts/icons';

const planned = () => import('./presentation/pages/planned-page').then((m) => m.PlannedPage);

export const routes: Routes = [
  { path: '', pathMatch: 'full', redirectTo: 'overview' },
  { path: 'blotter', title: 'Blotter', loadComponent: () => import('./presentation/blotter/blotter-page').then((m) => m.BlotterPage) },
  { path: 'overview', title: 'Overview', loadComponent: () => import('./presentation/overview/overview-page').then((m) => m.OverviewPage) },
  { path: 'import', title: 'Import', loadComponent: () => import('./presentation/import/import-page').then((m) => m.ImportPage) },
  { path: 'performance', title: 'Performance', loadComponent: () => import('./presentation/performance/performance-page').then((m) => m.PerformancePage) },
  { path: 'assistant', title: 'Assistant', loadComponent: planned },
  { path: 'knowledge', title: 'Knowledge base', loadComponent: planned },
  { path: 'events', title: 'Historical events', loadComponent: planned },
  { path: '**', redirectTo: 'overview' },
];

/** The only place where the layers are connected: each port of `application` gets its class from `infrastructure`. */
export const appConfig: ApplicationConfig = {
  providers: [
    provideBrowserGlobalErrorListeners(),
    // The page starts when its address is known, because the address says which session, analysis, and trade to open
    provideRouter(routes, withEnabledBlockingInitialNavigation()),
    provideHttpClient(withInterceptors([ownHeader])),
    provideIcons(),
    { provide: SessionGateway, useClass: HttpSessionGateway },
    { provide: BlotterGateway, useClass: HttpBlotterGateway },
    { provide: OverviewGateway, useClass: HttpOverviewGateway },
    { provide: PerformanceGateway, useClass: HttpPerformanceGateway },
    { provide: ImportGateway, useClass: HttpImportGateway },
    { provide: TicketGateway, useClass: HttpTicketGateway },
    { provide: Address, useClass: RouterAddress },
    { provide: Memory, useClass: LocalMemory },
    { provide: Download, useClass: BrowserDownload },
    { provide: TitleStrategy, useClass: PageTitle },
    { provide: MAT_FORM_FIELD_DEFAULT_OPTIONS, useValue: { appearance: 'outline', subscriptSizing: 'dynamic' } },
  ],
};
