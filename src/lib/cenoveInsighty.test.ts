import { describe, expect, it } from "vitest";
import { badgeText, klasifikujCenu, type CenovaStatistika } from "./cenoveInsighty";

const stat = (avg: number, min: number, max: number, bodu = 4, dnu = 4): CenovaStatistika => ({
  avgCena: avg, minCena: min, maxCena: max, bodu, dnu,
});

describe("klasifikujCenu", () => {
  it("nedá badge při méně než 2 bodech", () => {
    expect(klasifikujCenu(10, true, stat(20, 15, 25, 1, 1))).toBeNull();
  });

  it("1 epizoda ale 20 dní pozorování → badge je (dedupe semantika)", () => {
    // stabilní cena: po dedupe epizod má bodu=1, dnu=20 – historie je bohatá
    expect(klasifikujCenu(10, true, stat(20, 15, 25, 1, 20))?.typ).toBe("nejnizsi_cena");
  });

  it("1 epizoda a 1 den → badge není (skutečně málo dat)", () => {
    expect(klasifikujCenu(10, true, stat(20, 15, 25, 1, 1))).toBeNull();
  });

  it("nedá badge bez statistiky nebo při nulové ceně", () => {
    expect(klasifikujCenu(10, true, null)).toBeNull();
    expect(klasifikujCenu(0, true, stat(20, 15, 25))).toBeNull();
  });

  it("nejnižší cena má přednost před skutečnou slevou", () => {
    const b = klasifikujCenu(15, true, stat(25, 15, 30));
    expect(b?.typ).toBe("nejnizsi_cena");
  });

  it("min=max negeneruje nejnižší cenu (prázdný výrok)", () => {
    // cena 20 je zároveň min i max – jediná cenová hladina v historii
    const b = klasifikujCenu(20, false, stat(20, 20, 20));
    expect(b).toBeNull();
  });

  it("skutečná sleva: ≥10 % pod průměrem", () => {
    expect(klasifikujCenu(17.9, false, stat(20, 17, 25))?.typ).toBe("skutecna_sleva");
    expect(klasifikujCenu(18.5, false, stat(20, 17, 25))).toBeNull();
  });

  it("skutečná sleva nese delta proti průměru", () => {
    // 17 je nad minimem 16 (jinak by šlo o nejnižší cenu) a zároveň
    // pod prahem 20×0,9=18 → delta 15 % proti průměru 20
    const b = klasifikujCenu(17, false, stat(20, 16, 25));
    expect(b?.typ).toBe("skutecna_sleva");
    expect(b?.deltaPct).toBe(15);
    expect(badgeText(b!)).toContain("−15 %");
  });

  it("fake sleva: deklarovaná sleva při ceně na průměru", () => {
    expect(klasifikujCenu(19.5, true, stat(20, 15, 25))?.typ).toBe("bezna_cena");
    // bez deklarované slevy žádný fake signál
    expect(klasifikujCenu(19.5, false, stat(20, 15, 25))).toBeNull();
  });

  it("zdražení: >10 % nad průměrem", () => {
    expect(klasifikujCenu(22.5, false, stat(20, 15, 25))?.typ).toBe("zdrazeni");
    expect(klasifikujCenu(21.5, false, stat(20, 15, 25))).toBeNull();
  });

  it("reálná sleva poráží fake klasifikaci (pod průměrem zásadně)", () => {
    // deklarovaná sleva, ale cena je i skutečně nízká → skutecna/nejnižší
    const b = klasifikujCenu(17, true, stat(20, 16, 25));
    expect(b?.typ).toBe("skutecna_sleva");
  });
});
