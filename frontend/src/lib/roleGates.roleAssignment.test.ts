import { describe, it, expect } from 'vitest';
import { needsRoleAssignment } from './roleGates';

describe('needsRoleAssignment', () => {
  it('lets an approved user through', () => {
    expect(needsRoleAssignment({ approval_status: 'approved' })).toBe(false);
  });

  it('walls a pending user', () => {
    expect(needsRoleAssignment({ approval_status: 'pending' })).toBe(true);
  });

  it('walls a rejected user', () => {
    expect(needsRoleAssignment({ approval_status: 'rejected' })).toBe(true);
  });

  it('walls a status nobody has thought of yet', () => {
    expect(needsRoleAssignment({ approval_status: 'suspended' })).toBe(true);
    expect(needsRoleAssignment({ approval_status: '' })).toBe(true);
  });

  it('does NOT wall when the field is absent', () => {
    expect(needsRoleAssignment({})).toBe(false);
    expect(needsRoleAssignment(undefined)).toBe(false);
    expect(needsRoleAssignment(null)).toBe(false);
  });

  it('is not fooled by casing or padding', () => {
    expect(needsRoleAssignment({ approval_status: 'Approved' })).toBe(true);
    expect(needsRoleAssignment({ approval_status: ' approved' })).toBe(true);
  });
});
