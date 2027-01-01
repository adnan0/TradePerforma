import { Component } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter, Router } from '@angular/router';

import { fakes, INFO, provideFakes, session } from '../../../testing/examples';
import { Problem } from '../../application/problem';
import { provideIcons } from '../parts/icons';
import { Shell } from './shell';

@Component({ selector: 'tp-empty', template: '' })
class Empty {}

let f: ReturnType<typeof fakes>;
let made: ComponentFixture<Shell>;
const page = () => made.nativeElement as HTMLElement;
const show = async () => {
  made = TestBed.createComponent(Shell);
  for (let i = 0; i < 5; i++) await made.whenStable();
};
const menu = () => [...page().querySelectorAll('nav a')].map((a) => a.querySelector('.mdc-list-item__content')!.textContent.trim());
beforeEach(() => {
  f = fakes();
  TestBed.configureTestingModule({ providers: [...provideFakes(f), provideRouter([{ path: '**', component: Empty }]), provideIcons()] });
});

it('the menu has the pages, and the historical events only when they are switched on', async () => {
  await show();
  expect(menu()).toEqual(['Overview', 'Blotter', 'Import', 'Performance', 'Assistant', 'Knowledge base']);
  f.sessions.appInfo.mockResolvedValue({ ...INFO, historicalEvents: true });
  made.componentInstance['session'].tryAgain();
  for (let i = 0; i < 5; i++) await made.whenStable();
  expect(menu().at(-1)).toBe('Historical events');
});

it('every page keeps the session in its address', async () => {
  await show();
  expect([...page().querySelectorAll('nav a')].every((a) => a.getAttribute('href')!.includes('session=s1'))).toBe(true);
  expect(page().querySelector('footer')!.textContent).toBe('For information only.');
});

it('a database that does not answer is one message with a way to try again', async () => {
  f.sessions.list.mockRejectedValueOnce(new Problem('DATABASE_UNAVAILABLE', 'The database does not answer.'));
  await show();
  expect([page().querySelector('router-outlet'), page().querySelector('[role=alert]')!.textContent.includes('The database does not answer.')]).toEqual([null, true]);
  [...page().querySelectorAll('button')].find((b) => b.textContent.includes('Try again'))!.click();
  for (let i = 0; i < 5; i++) await made.whenStable();
  expect([page().querySelector('router-outlet') === null, page().querySelector('[role=alert]')]).toEqual([false, null]);
});

it('without a session the first step is to create one', async () => {
  f.sessions.sessions = [];
  await show();
  expect(page().textContent).toContain('Create your first session');
  const [name, isPractice] = page().querySelectorAll<HTMLInputElement>('tp-welcome input');
  const create = page().querySelector<HTMLButtonElement>('tp-welcome button[type=submit]')!;
  create.click();
  await made.whenStable();
  expect([f.sessions.create.mock.calls.length, page().textContent.includes('Give the session a name.')]).toEqual([0, true]);
  name!.value = 'Q1';
  name!.dispatchEvent(new Event('input'));
  isPractice!.click();
  create.click();
  await vi.waitFor(() => expect(f.sessions.create).toHaveBeenCalledWith('Q1', true));
  // The next step is the import
  await vi.waitFor(() => expect([f.address.opened.at(-1)?.page, f.address.place().session]).toEqual(['/import', 'new']));
});

it('another session can be created from the menu', async () => {
  await show();
  page().querySelector<HTMLButtonElement>('button[aria-haspopup=menu]')!.click();
  await made.whenStable();
  [...document.querySelectorAll<HTMLButtonElement>('.mat-mdc-menu-item')].find((b) => b.textContent.includes('New session'))!.click();
  await made.whenStable();
  const window = document.querySelector('mat-dialog-container')!;
  const name = window.querySelector('input')!;
  window.querySelector<HTMLButtonElement>('button[type=submit]')!.click();
  await made.whenStable();
  expect([f.sessions.create.mock.calls.length, window.textContent.includes('Give the session a name.')]).toEqual([0, true]);
  name.value = 'Q1';
  name.dispatchEvent(new Event('input'));
  window.querySelector<HTMLButtonElement>('button[type=submit]')!.click();
  await vi.waitFor(() => expect(f.sessions.create).toHaveBeenCalledWith('Q1', false));
});

it('a session is deleted only after a question', async () => {
  f.sessions.sessions = [session('s1', { name: 'Autumn', isPractice: true }), session('s2')];
  await show();
  page().querySelector<HTMLButtonElement>('button[aria-haspopup=menu]')!.click();
  await made.whenStable();
  [...document.querySelectorAll<HTMLButtonElement>('.mat-mdc-menu-item')].find((b) => b.textContent.includes('Delete this session'))!.click();
  await made.whenStable();
  const window = document.querySelector('mat-dialog-container')!;
  expect([f.sessions.delete.mock.calls.length, window.querySelector('h2')!.textContent]).toEqual([0, 'Delete Autumn?']);
  [...window.querySelectorAll('button')].find((b) => b.textContent.includes('Delete session'))!.click();
  await vi.waitFor(() => expect(f.sessions.delete).toHaveBeenCalledWith('s1'));
});

it('the open page is marked whatever else stands in its address', async () => {
  await TestBed.inject(Router).navigateByUrl('/blotter?trade=x');
  await show();
  expect([...page().querySelectorAll('nav a[aria-current=page]')].map((a) => a.querySelector('.mdc-list-item__content')!.textContent.trim())).toEqual(['Blotter']);
});
