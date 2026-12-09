import { describe, expect, it } from 'vitest';
import { getKycImageValidationError, MAX_KYC_IMAGE_SIZE_BYTES } from './kycImageValidation';

describe('KYC image validation', () => {
  it('accepts supported image types within the size limit', () => {
    expect(getKycImageValidationError({ type: 'image/jpeg', size: 1024 })).toBeNull();
    expect(getKycImageValidationError({ type: 'image/png', size: MAX_KYC_IMAGE_SIZE_BYTES })).toBeNull();
    expect(getKycImageValidationError({ type: 'image/webp', size: 1024 })).toBeNull();
  });

  it('rejects unsupported file types', () => {
    expect(getKycImageValidationError({ type: 'application/pdf', size: 1024 })).toBe(
      'Choose a JPG, PNG, or WebP image.'
    );
  });

  it('rejects images larger than 5 MB', () => {
    expect(
      getKycImageValidationError({ type: 'image/jpeg', size: MAX_KYC_IMAGE_SIZE_BYTES + 1 })
    ).toBe('Choose an image smaller than 5 MB.');
  });
});
