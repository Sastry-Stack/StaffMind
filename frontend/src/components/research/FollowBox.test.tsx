import { describe, expect, it, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

const follow = vi.fn();
vi.mock('@/lib/api/endpoints', async (orig) => {
  const real = await orig<typeof import('@/lib/api/endpoints')>();
  return { ...real, Research: { ...real.Research, follow: (q: string) => follow(q) } };
});
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

import { FollowBox } from './FollowBox';

describe('FollowBox', () => {
  beforeEach(() => { follow.mockReset(); });

  it('submits the typed query and clears', async () => {
    follow.mockResolvedValue({
      id: 's1', kind: 'company', display_name: 'Brightwater Mutual', record: null,
      website_domain: 'brightwater.example', company_number: null, linkedin_url: null,
      origin: 'followed', watch: true, follow_competitors: false, followed_at: null,
    });
    const onFollowed = vi.fn();
    render(<FollowBox onFollowed={onFollowed} />);
    const box = screen.getByRole('textbox', {
      name: "A company name or website, or a person's LinkedIn page",
    });
    fireEvent.change(box, { target: { value: '  brightwater.example ' } });
    fireEvent.click(screen.getByRole('button', { name: 'Follow' }));
    await waitFor(() => expect(follow).toHaveBeenCalledWith('brightwater.example'));
    await waitFor(() => expect(box).toHaveValue(''));
    expect(onFollowed).toHaveBeenCalledTimes(1);
  });

  it('answers an empty Follow on the field instead of sending it', async () => {
    render(<FollowBox onFollowed={vi.fn()} />);
    const button = screen.getByRole('button', { name: 'Follow' });
    expect(button).not.toBeDisabled();
    fireEvent.click(button);
    await waitFor(() => expect(screen.getByRole('textbox')).toHaveAttribute('aria-invalid', 'true'));
    expect(follow).not.toHaveBeenCalled();
  });
});
