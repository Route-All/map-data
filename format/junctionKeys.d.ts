export declare const SCHEMA: 1;
export declare const BUCKETS: 64;
export declare function roadKey(raw: string | null | undefined, state: string): string | null;
export declare function refKeys(ref: string | null | undefined, state: string): string[];
export declare function isNumbered(key: string): boolean;
export declare function pairKey(a: string, b: string): string;
export declare function bucketOf(pairKey: string): number;
