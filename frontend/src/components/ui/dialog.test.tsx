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
    openDialog('sm:max-w-md max-h-[85vh] overflow-y-auto');
    const cls = screen.getByRole('dialog').className;
    expect(cls).toContain('[&>*]:min-w-0');
    expect(cls).toContain('sm:max-w-md');
    expect(cls).toContain('overflow-y-auto');
  });
});
