type GraphReadPlan = {
  scopeKey: string;
  options: { domains?: string[]; layout: "hub" };
};

export function graphReadPlan(domains: string[]): GraphReadPlan {
  return {
    scopeKey: JSON.stringify({ domains: [...domains].sort(), layout: "hub", cone: 1 }),
    options: { ...(domains.length ? { domains } : {}), layout: "hub" },
  };
}
