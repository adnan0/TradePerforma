import { Component, computed, inject } from '@angular/core';
import { MatIconButton } from '@angular/material/button';
import { MatDialog } from '@angular/material/dialog';
import { MatIcon } from '@angular/material/icon';
import { MatListItem, MatListItemIcon, MatListItemMeta, MatNavList } from '@angular/material/list';
import { MatMenu, MatMenuItem, MatMenuTrigger } from '@angular/material/menu';
import { MatProgressBar } from '@angular/material/progress-bar';
import { type IsActiveMatchOptions, RouterLink, RouterLinkActive, RouterOutlet } from '@angular/router';

import { BlotterStore } from '../../application/blotter.store';
import { LookStore } from '../../application/look.store';
import { SessionStore } from '../../application/session.store';
import { counted } from '../../domain/figures';
import { Welcome } from '../overview/welcome';
import { ProblemNotice } from '../parts/problem-notice';
import { ConfirmDialog, NewSessionDialog, type Question } from './dialogs';

interface Item {
  readonly path: string;
  readonly name: string;
  readonly icon: string;
}

const TRADES: readonly Item[] = [
  { path: '/blotter', name: 'Blotter', icon: 'blotter' },
  { path: '/import', name: 'Import', icon: 'import' },
];
const INSIGHTS: readonly Item[] = [
  { path: '/performance', name: 'Performance', icon: 'performance' },
  { path: '/assistant', name: 'Assistant', icon: 'assistant' },
  { path: '/knowledge', name: 'Knowledge base', icon: 'knowledge' },
];
const EVENTS: Item = { path: '/events', name: 'Historical events', icon: 'events' };

/** The burgundy frame with the menu, and the white sheet with the page. */
@Component({
  selector: 'tp-shell',
  imports: [
    MatIcon, MatIconButton, MatListItem, MatListItemIcon, MatListItemMeta, MatMenu, MatMenuItem, MatMenuTrigger, MatNavList, MatProgressBar, ProblemNotice, RouterLink,
    RouterLinkActive, RouterOutlet, Welcome,
  ],
  templateUrl: './shell.html',
})
export class Shell {
  protected readonly session = inject(SessionStore);
  protected readonly look = inject(LookStore);
  /** The entry of the open page is marked whatever session, analysis, or trade is open. */
  protected readonly samePage: IsActiveMatchOptions = { paths: 'subset', queryParams: 'ignored', matrixParams: 'ignored', fragment: 'ignored' };
  private readonly blotter = inject(BlotterStore);
  private readonly dialog = inject(MatDialog);

  protected readonly groups = computed(() => [
    { name: '', items: [{ path: '/overview', name: 'Overview', icon: 'overview' }] },
    { name: 'Trades', items: TRADES },
    { name: 'Insights', items: this.session.info()?.historicalEvents ? [...INSIGHTS, EVENTS] : INSIGHTS },
  ]);
  /** The page itself is not in the address of another one, only the session and the analysis. */
  protected readonly place = computed(() => ({ session: this.session.currentId(), run: this.session.run()?.id ?? null }));
  protected readonly count = computed(() => (this.blotter.blotter() ? this.blotter.rows().length : null));
  protected readonly note = computed(() => {
    const [session, count] = [this.session.current(), this.count()];
    return `${session?.isPractice ? 'Simulated' : 'Session'}${count === null ? '' : `, ${counted(count)}`}`;
  });

  protected changeLook(): void {
    const isDark = this.look.chosen() ? this.look.chosen() === 'dark' : matchMedia('(prefers-color-scheme: dark)').matches;
    this.look.choose(isDark ? 'light' : 'dark');
  }

  protected newSession(): void {
    this.dialog.open(NewSessionDialog, { width: '480px' });
  }

  protected deleteSession(): void {
    const session = this.session.current();
    if (!session) return;
    const data: Question = {
      title: `Delete ${session.name}?`,
      text: "This removes the session's trades, results, and conversations. It cannot be undone. Your original files are not touched.",
      yes: 'Delete session',
      run: () => this.session.delete(session.id),
    };
    this.dialog.open(ConfirmDialog, { width: '480px', data });
  }
}
