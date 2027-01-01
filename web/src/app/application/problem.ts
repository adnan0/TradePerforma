/** Why something did not work, in words for the user. */
export class Problem extends Error {
  constructor(
    readonly code: string,
    message: string,
    readonly reasons: readonly string[] = [],
  ) {
    super(message);
    this.name = 'Problem';
  }
}

export const NO_ANSWER = new Problem('NO_ANSWER', 'The app does not answer. Check that it is still running in its terminal window, and then try again.');

export function asProblem(error: unknown): Problem {
  if (error instanceof Problem) return error;
  // A signal resource wraps what its loader threw
  const cause = error instanceof Error ? error.cause : undefined;
  return cause instanceof Problem ? cause : new Problem('UNEXPECTED', 'Something went wrong on this page. Reload it and try again.');
}
