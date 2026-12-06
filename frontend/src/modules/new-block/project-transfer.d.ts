import type { Block } from './model';
export const ACTS_ORIGIN: string;
export const SCHEME_ORIGIN: string;
export function createActsLink(options: { getBlocks: () => Block[]; onStatus: (message: string) => void }): { open(): void; update(): void; dispose(): void };
