import { Injectable, type Provider } from '@angular/core';
import { DateAdapter, MAT_DATE_FORMATS, MAT_NATIVE_DATE_FORMATS, type MatDateFormats, NativeDateAdapter } from '@angular/material/core';

import { dayText, readDay } from '../../domain/time';

const AS_IN_TABLES = 'day';

/** The calendar of Material with the dates of this product: `11 Dec 2026`. */
@Injectable()
class Days extends NativeDateAdapter {
  override parse(value: unknown): Date | null {
    return typeof value === 'string' && value.trim() ? (readDay(value) ?? this.invalid()) : null;
  }

  override format(date: Date, format: object | string): string {
    return format === AS_IN_TABLES ? dayText(date) : super.format(date, format as object);
  }
}

const FORMATS: MatDateFormats = { ...MAT_NATIVE_DATE_FORMATS, display: { ...MAT_NATIVE_DATE_FORMATS.display, dateInput: AS_IN_TABLES } };

export const provideDays = (): Provider[] => [
  { provide: DateAdapter, useClass: Days },
  { provide: MAT_DATE_FORMATS, useValue: FORMATS },
];
