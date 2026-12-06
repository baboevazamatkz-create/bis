export const CLIENT_ROLE: string;
export function canonicalRole(role: string): string;
export function representativeFields(row: { representativeName?: unknown; representativePosition?: unknown; contact?: unknown }): { representativeName: string; representativePosition: string; contact: string };
export function representativeText(row: { representativeName?: unknown; representativePosition?: unknown; contact?: unknown }): string;
