import type { BadgeProps } from '@aurora-reactkit/components/badge';
import type { Status } from './api';

export const STATE_BADGE: Record<Status['state'], BadgeProps['variant']> = {
  ready: 'success',
  building: 'accent',
  waiting: 'neutral',
  failed: 'critical',
};
