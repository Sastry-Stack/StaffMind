/**
 * Dialog containment guards.
 *
 * DialogContent is a CSS grid. A grid item's automatic minimum size is its
 * min-content width, so ONE nowrap child — a long document filename in the
 * Supporting-documents section, a wide table cell — used to stretch the track
 * past max-w-* and render the form controls outside the dialog's own
 * background (reported on Log Activity after a file upload).
 *
 * jsdom does no layout, so these are class-level guards: they pin the law in
 * the ONE shared dialog (rule 12) rather than in each caller.
 */
import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';

import { Dialog, DialogContent, DialogHeader, DialogTitle } from './dialog';

const openDialog = (className?: string) =>
  render(
    <Dialog open>
      <DialogContent className={className}>
        <DialogHeader><DialogTitle>Guarded</DialogTitle></DialogHeader>
        <div>body</div>
      </DialogContent>
    </Dialog>,
  );

describe('DialogContent', () => {
  it('pins every direct child to min-width:0 so nothing can widen the dialog', () => {
    openDialog();
    expect(screen.getByRole('dialog').className).toContain('[&>*]:min-w-0');
  });

  it('keeps the containment class when a caller passes its own width/scroll', () => {
    // twMerge must not drop the arbitrary variant while resolving max-w-*.
    openDialog('sm:max-w-md max-h-[85vh] overflow-y-auto');
    const cls = screen.getByRole('dialog').className;
    expect(cls).toContain('[&>*]:min-w-0');
    expect(cls).toContain('sm:max-w-md');
    expect(cls).toContain('overflow-y-auto');
  });
});
