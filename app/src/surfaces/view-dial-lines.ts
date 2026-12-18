export const HIDDEN_LINES: ReadonlySet<string> = new Set(["MENTIONS", "GOVERNS", "PATH_PARENT_OF", "IN_DOMAIN", "PARENT_OF", "CROSSES", "TYPED"]);
export type Hops = 1 | 2 | 3;
export const HOPS: readonly Hops[] = [1, 2, 3];
