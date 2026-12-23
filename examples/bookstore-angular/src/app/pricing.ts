import { InjectionToken } from "@angular/core";

export const PRICING = new InjectionToken<Pricing>("PRICING");

export interface Pricing {
  label(amount: number): string;
}

export class DefaultPricing implements Pricing {
  label(amount: number): string {
    return `$${amount}`;
  }
}
