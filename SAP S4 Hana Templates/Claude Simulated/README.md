# Mock SAP S/4HANA data – Weber Beverages, plant 1010

Simulated OData V2 responses for the Agent 007+ "with SAP" mode. Fictional data.
Use together with the three warehouse files (Inventory_free_text_location.xlsx,
Inventory_split_location.xlsx, Lagerbestand_DE.xlsx).

| File | Mimics | Content |
|---|---|---|
| s4_products.json | API_PRODUCT_SRV / A_Product with $expand=to_Description, to_ProductUnitsOfMeasure, to_ProductStorage, to_Plant/to_StorageLocation | 15 products |
| s4_stock.json | API_MATERIAL_STOCK_SRV / A_MatlStkInAcctMod | 14 stock rows, plant 1010, storage location 0001, in pieces |
| s4_plants.json | Plant and storage location list (simplified) | Plant 1010, storage location 0001 |

## How products link to the warehouse files

S/4HANA uses its own numbers (4711, 4712, …). The customer's item number (MM-400, …)
is stored in `ProductOldID`. The GTIN is in `ProductStandardID`.

## Planted problems the agent should find

1. **Crate size conflict** – 4711 / MM-400: S/4HANA says 1 crate = 24 PC; the files imply 20
   (6 crates = 120 PC in S/4HANA stock).
2. **Missing weight** – 4711 / MM-400: GrossWeight and NetWeight are 0.000.
3. **Missing temperature condition** – 4711 / MM-400 is dairy but TemperatureConditionInd is empty
   (MM-410 and KM-100 have "02" = chilled, an illustrative code).
4. **Not extended to the plant** – 5501 / KM-100 fresh milk exists only in plant 1710, not 1010,
   and has no stock in 1010, although the warehouse files show 10 crates in cold room K1.
5. **No old ID** – 5002 apple juice has an empty ProductOldID; it must be matched to AJ-100 by GTIN
   or description, with a person's confirmation.
6. **Stock does not reconcile** – 4802 / WA-151: S/4HANA 200 PC vs. files 35 crates × 6 = 210 PC.
7. **Product missing in S/4HANA** – EMP-01 empty crates (deposit) is in the files but not in S/4HANA;
   it cannot be replicated to LGM.
8. **Resolved by S/4HANA** – MM-410 is missing from the Products sheet of
   Inventory_split_location.xlsx but exists in S/4HANA (4712), so the reference check passes in
   "with SAP" mode.

All other products and stock figures match the warehouse files (crates × pieces per crate).

## VERIFY against a real system

Confirmed on the Business Accelerator Hub page for A_Product: Product, ProductType, ProductOldID,
BaseUnit, GrossWeight, NetWeight, WeightUnit, MaterialVolume, VolumeUnit, ProductGroup and the
`d` wrapper. Taken from SAP documentation, still to check: the expanded entity names and fields
(to_ProductUnitsOfMeasure: AlternativeUnit, QuantityNumerator, QuantityDenominator;
to_ProductStorage: TemperatureConditionInd, TotalShelfLife, MinRemainingShelfLife;
to_Plant; ProductStandardID), the stock entity fields, and the unit codes (PC, CR, TRY, BOX, CS),
which depend on the system's configuration and logon language.
