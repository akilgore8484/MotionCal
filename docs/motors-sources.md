# Where MotionCal's motor list comes from

Every number in `motioncal/data/motors.json` was read on 2026-12-21 from the motor maker's own public datasheet or product page. Where the maker's datasheet was only reachable as a copy hosted by an authorised reseller, the entry's note says so. Nothing was taken from another project's motor database, from printer configurations, from forums or from memory, and nothing was estimated or filled in from a similar model. A motor whose values could not be read from such a source is not in the list; those are named at the end, with the reason.

**70 motors:** LDO 43, Moons 2, Motech 11, StepperOnline 14. E3D: none (see the end).

## How the values were read

* **LDO**: the datasheets are drawings without a text layer. Each was opened as a picture and the specification table read by eye: 28 from LDO's own repository https://github.com/LDOMotors/ldo-stepper-datasheets (commit fdc453d of 2021-09-28), 15 from LDO datasheet files that the reseller Filastruder links from its LDO motor pages (https://filastruder.com/products/ldo-stepper-motors-nema-17 and https://www.filastruder.com/products/ldo-stepper-motors-nema-14).
* **StepperOnline**: the "Full Datasheet" file of each model on StepperOnline's own file server, opened as a picture and read by eye. For 17HS19-2004S1, 17HM19-2004S and 17HS16-2004S1 the product page on omc-stepperonline.com was read as well and gives the same values.
* **MOONS'**: the specification table of each model's own product page on moonsindustries.com.
* **Motech**: the model tables on Motech's own NEMA 17 pages (1.8° and 0.9°), read from the page's table rows.

Units in the file: resistance in ohm, inductance in henry, holding torque in N·m, rated current in ampere per phase. Where a sheet gives the torque in two units, the SI figure printed on the sheet was used; where it gives only kg·cm, it was converted with 1 kgf·cm = 0.0980665 N·m. The value exactly as printed is kept in each entry's note. Tolerances printed on the sheets (typically ±10–20 % on resistance and inductance) are not stored.

## LDO (43)

| name | steps/rev | A | ohm | mH | N·m | source (read 2026-12-21) | note |
|---|---|---|---|---|---|---|---|
| `ldo-35sth48-1684ah(vrn)` | 200 | 1.68 | 1.65 | 2.8 | 0.4 | https://github.com/LDOMotors/ldo-stepper-datasheets/blob/master/custom/voron/voron0/Voron%20V0.1%20Motor%20Kit%20RevA.pdf | NEMA 14, the A/B (X/Y) motor of LDO's Voron V0.1 motor kit sheet (page 2); torque printed as 0.4N-m (3.5lb-in) |
| `ldo-36sth17-1004ah` | 200 | 1 | 10 | 6 | 0.1 | https://cdn.shopify.com/s/files/1/0239/9287/files/LDO-36STH17-1004AH_RevA.pdf | LDO's datasheet as hosted by the reseller Filastruder; 36 mm round pancake motor; torque printed as >=100 mNm |
| `ldo-36sth17-1004ahg(vrn)` | 200 | 1 | 10 | 6 | 0.1 | https://github.com/LDOMotors/ldo-stepper-datasheets/blob/master/custom/voron/voron0/Voron%20V0.1%20Motor%20Kit%20RevA.pdf | 36 mm round pancake motor from LDO's Voron V0.1 motor kit sheet (page 1); torque printed as 100mN-m MIN |
| `ldo-36sth20-1004ahg(xh)` | 200 | 1 | 2.1 | 1.6 | 0.1 | https://cdn.shopify.com/s/files/1/0239/9287/files/HT_LDO-36STH20-1004AHG_XH_RevA.pdf | LDO's datasheet as hosted by the reseller Filastruder; 36 mm round pancake motor; torque printed as 100mN-m MIN |
| `ldo-42sth20-1004as-mm(vrn)` | 200 | 1 | 7.2 | 7 | 0.18 | https://github.com/LDOMotors/ldo-stepper-datasheets/blob/master/nema17%2842mm_frame%29/LDO-42STH20-1004AS-MM%28VRN%29%20RevA.pdf | torque printed as 1.8Kgf-cm (18N-cm) |
| `ldo-42sth20-1004as1` | 200 | 1 | 7.2 | 7 | 0.18 | https://cdn.shopify.com/s/files/1/0239/9287/files/SUPER-SLIM_1.8_LDO-42STH20-1004AS1_RevA.pdf | LDO's datasheet as hosted by the reseller Filastruder; torque printed as >=18Ncm |
| `ldo-42sth25-1404mac(tim)` | 400 | 1.4 | 2.4 | 5.5 | 0.18 | https://cdn.shopify.com/s/files/1/0239/9287/files/LDO-42STH25-1404MAC_TIM_RevA.pdf | LDO's datasheet as hosted by the reseller Filastruder; torque printed as >=18N.cm |
| `ldo-42sth34-1334ma` | 400 | 1.33 | 2.1 | 2.5 | 0.13 | https://github.com/LDOMotors/ldo-stepper-datasheets/blob/master/nema17%2842mm_frame%29/LDO-42STH34-1334MA%20RevA.pdf | torque printed as 1.3 Kgf-cm (0.13Nm) |
| `ldo-42sth38-1334ma` | 400 | 1.33 | 1.9 | 5.7 | 0.34 | https://github.com/LDOMotors/ldo-stepper-datasheets/blob/master/nema17%2842mm_frame%29/LDO-42STH38-1334MA%20RevA.pdf | torque printed as 3.4 Kgf-cm (0.34Nm) |
| `ldo-42sth38-1684ac(tim)` | 200 | 1.68 | 1.65 | 3.6 | 0.353 | https://cdn.shopify.com/s/files/1/0239/9287/files/LDO-42STH38-1684AC_TIM_RevA.pdf | LDO's datasheet as hosted by the reseller Filastruder, which sells it as 42STH40-1684AC; torque printed as >=3.6 Kg-cm, converted |
| `ldo-42sth38-1684mac(tim)` | 400 | 1.68 | 1.65 | 3.2 | 0.3236 | https://cdn.shopify.com/s/files/1/0239/9287/files/LDO-42STH38-1684MAC_TIM_RevA.pdf | LDO's datasheet as hosted by the reseller Filastruder, which sells it as 42STH40-1684MAC; torque printed as >=3.3 Kg-cm, converted |
| `ldo-42sth40-1004ash` | 200 | 1 | 4.1 | 11.5 | 0.48 | https://cdn.shopify.com/s/files/1/0239/9287/files/LDO-42STH40-1004ASH_RevA.pdf | LDO's datasheet as hosted by the reseller Filastruder; torque printed as >=0.48N.m |
| `ldo-42sth40-1204ac` | 200 | 1.2 | 3 | 6 | 0.4315 | https://github.com/LDOMotors/ldo-stepper-datasheets/blob/master/nema17%2842mm_frame%29/LDO-42STH40-1204AC%20RevB.pdf | torque printed as >=4.4Kg-cm, converted |
| `ldo-42sth40-1684a(c2.0)` | 200 | 1.68 | 1.65 | 4.1 | 0.45 | https://github.com/LDOMotors/ldo-stepper-datasheets/blob/master/nema17%2842mm_frame%29/LDO-42STH40-1684A%28C2.0%29%20RevA.pdf | torque printed as 4.5Kgf-cm (450mN-m) |
| `ldo-42sth40-1684ac` | 200 | 1.68 | 1.65 | 3.6 | 0.45 | https://github.com/LDOMotors/ldo-stepper-datasheets/blob/master/nema17%2842mm_frame%29/LDO-42STH40-1684AC%20RevA.pdf | torque printed as 4.5 Kgf-cm(0.45Nm) MIN |
| `ldo-42sth40-1684cl200e` | 200 | 1.68 | 1.65 | 4.1 | 0.45 | https://github.com/LDOMotors/ldo-stepper-datasheets/blob/master/nema17%2842mm_frame%29/LDO-42STH40-1684CL200E%20RevA.pdf | lead screw (linear) motor; torque printed as 450mN-m MIN |
| `ldo-42sth40-1684cl275e` | 200 | 1.68 | 1.65 | 4.1 | 0.45 | https://github.com/LDOMotors/ldo-stepper-datasheets/blob/master/nema17%2842mm_frame%29/LDO-42STH40-1684CL275E%20RevA.pdf | lead screw (linear) motor; torque printed as 450mN-m MIN |
| `ldo-42sth40-1684cl600e(tr88)` | 200 | 1.68 | 1.65 | 4.1 | 0.45 | https://github.com/LDOMotors/ldo-stepper-datasheets/blob/master/nema17%2842mm_frame%29/LDO-42STH40-1684CL600E%28TR88%29%20RevA.pdf | lead screw (linear) motor; torque printed as 450mN-m MIN |
| `ldo-42sth40-1684lb300e` | 200 | 1.68 | 1.65 | 3.2 | 0.5 | https://github.com/LDOMotors/ldo-stepper-datasheets/blob/master/nema17%2842mm_frame%29/LDO-42STH40-1684LB300E%20RevA.pdf | ball screw (linear) motor; torque printed as 5 Kgf-cm(0.5N-m) MIN |
| `ldo-42sth40-1684mac` | 400 | 1.68 | 1.65 | 3.2 | 0.33 | https://github.com/LDOMotors/ldo-stepper-datasheets/blob/master/nema17%2842mm_frame%29/LDO-42STH40-1684MAC%20RevA.pdf | torque printed as 3.3 Kgf-cm (0.33Nm) |
| `ldo-42sth40-2004ac` | 200 | 2 | 1.1 | 2.6 | 0.45 | https://github.com/LDOMotors/ldo-stepper-datasheets/blob/master/nema17%2842mm_frame%29/LDO-42STH40-2004AC%20RevA.pdf | torque printed as 4.5 Kgf-cm(0.45Nm) MIN |
| `ldo-42sth47-1684mac` | 400 | 1.68 | 1.65 | 2.8 | 0.3923 | https://cdn.shopify.com/s/files/1/0239/9287/files/LDO-42STH47-1684MAC_RevA_9f61050a-7275-4b98-a6c5-9f28bd0cb2b7.pdf | LDO's datasheet as hosted by the reseller Filastruder, which sells it as 42STH48-1684MAC; torque printed as >= 4.0 Kg-cm, converted |
| `ldo-42sth48-1204ac` | 200 | 1.2 | 5.2 | 7 | 0.4903 | https://github.com/LDOMotors/ldo-stepper-datasheets/blob/master/nema17%2842mm_frame%29/LDO-42STH48-1204AC%20RevB.pdf | torque printed as >=5.0Kg-cm, converted |
| `ldo-42sth48-1684a` | 200 | 1.68 | 1.65 | 2.8 | 0.5 | https://github.com/LDOMotors/ldo-stepper-datasheets/blob/master/nema17%2842mm_frame%29/LDO-42STH48-1684A%20RevA.pdf | torque printed as 5.0 Kgf-cm (0.5N-m) |
| `ldo-42sth48-1684ac` | 200 | 1.68 | 1.65 | 2.8 | 0.5 | https://github.com/LDOMotors/ldo-stepper-datasheets/blob/master/nema17%2842mm_frame%29/LDO-42STH48-1684AC%20RevA.pdf | torque printed as 5 Kgf-cm(0.5N-m) MIN; the sheet says: used P/N LDO-42STH47-1684AC Also found as: `ldo-42sth47-1684ac`. |
| `ldo-42sth48-1684bc` | 200 | 1.68 | 1.65 | 4.1 | 0.5 | https://github.com/LDOMotors/ldo-stepper-datasheets/blob/master/nema17%2842mm_frame%29/LDO-42STH48-1684BC%20RevA.pdf | torque printed as 5 Kgf-cm(0.5N-m) MIN; the sheet says: used P/N LDO-42STH47-1684BC Also found as: `ldo-42sth47-1684bc`. |
| `ldo-42sth48-1684l430e(rcp)` | 400 | 1.68 | 1.65 | 2.8 | 0.44 | https://github.com/LDOMotors/ldo-stepper-datasheets/blob/master/nema17%2842mm_frame%29/LDO-42STH48-1684L430E%20RevA.pdf | lead screw (linear) motor, 0.9 degree; torque printed as 4.4 Kgf-cm (0.44Nm) |
| `ldo-42sth48-1684lb300e` | 200 | 1.68 | 1.65 | 2.8 | 0.5 | https://github.com/LDOMotors/ldo-stepper-datasheets/blob/master/nema17%2842mm_frame%29/LDO-42STH48-1684LB300E%20RevA.pdf | ball screw (linear) motor; torque printed as 5 Kgf-cm(0.5N-m) MIN |
| `ldo-42sth48-1684mac` | 400 | 1.68 | 1.65 | 2.8 | 0.44 | https://github.com/LDOMotors/ldo-stepper-datasheets/blob/master/nema17%2842mm_frame%29/LDO-42STH48-1684MAC%20RevA.pdf | torque printed as 4.4 Kgf-cm (0.44Nm) |
| `ldo-42sth48-1684mcl325e` | 400 | 1.68 | 1.65 | 4.1 | 0.44 | https://github.com/LDOMotors/ldo-stepper-datasheets/blob/master/nema17%2842mm_frame%29/LDO-42STH48-1684MCL325E%20RevA.pdf | lead screw (linear) motor, 0.9 degree; torque printed as 440mN-m MIN |
| `ldo-42sth48-1684mcl520e` | 400 | 1.68 | 1.65 | 4.1 | 0.44 | https://github.com/LDOMotors/ldo-stepper-datasheets/blob/master/nema17%2842mm_frame%29/LDO-42STH48-1684MCL520E%20RevA.pdf | lead screw (linear) motor, 0.9 degree; torque printed as 440mN-m MIN |
| `ldo-42sth48-2004ac` | 200 | 2 | 1.4 | 3 | 0.59 | https://github.com/LDOMotors/ldo-stepper-datasheets/blob/master/nema17%2842mm_frame%29/LDO-42STH48-2004AC%20RevA.pdf | torque printed as 5.9Kgf-cm (59N-cm) |
| `ldo-42sth48-2004mac` | 400 | 2 | 1.4 | 2.8 | 0.49 | https://github.com/LDOMotors/ldo-stepper-datasheets/blob/master/nema17%2842mm_frame%29/LDO-42STH48-2004MAC%20RevA.pdf | torque printed as 4.9 Kgf-cm (0.49Nm) |
| `ldo-42sth48-2004mac(s46)` | 400 | 2 | 1.4 | 2.8 | 0.49 | https://github.com/LDOMotors/ldo-stepper-datasheets/blob/master/nema17%2842mm_frame%29/LDO-42STH48-2004MAC%28S46%29%20RevB.pdf | 46 mm shaft version; torque printed as 4.9 Kgf-cm (0.49Nm) |
| `ldo-42sth48-2504ac` | 200 | 2.5 | 1.2 | 1.5 | 0.55 | https://cdn.shopify.com/s/files/1/0239/9287/files/LDO-42STH48-2504AC_RevA.pdf | LDO's datasheet as hosted by the reseller Filastruder; torque printed as 5.5Kgf-cm (55N-cm); the sheet says: was LDO-42STH47-2504AC Also found as: `ldo-42sth47-2504ac`. |
| `ldo-42sth48-2504mac(f)` | 400 | 2.5 | 1.2 | 1.5 | 0.45 | https://cdn.shopify.com/s/files/1/0239/9287/files/LDO-42STH48-2504MACF_RevA-technical-datasheet.pdf | LDO's datasheet as hosted by the reseller Filastruder; torque printed as 4.5Kgf-cm (45N-cm) |
| `ldo-42sth48-2504mac(s46)(tim)` | 400 | 2.5 | 1.2 | 1.5 | 0.45 | https://cdn.shopify.com/s/files/1/0239/9287/files/LDO-42STH48-2504MAC_S46_TIM_RevA.pdf | LDO's datasheet as hosted by the reseller Filastruder; 46 mm shaft version; torque printed as 4.5Kgf-cm (45N-cm) |
| `ldo-42sth48-2804ac` | 200 | 2.8 | 0.7 | 0.6 | 0.42 | https://cdn.shopify.com/s/files/1/0239/9287/files/LDO-42STH48-2804AC_RevA.pdf | LDO's datasheet as hosted by the reseller Filastruder; torque printed as 4.2Kgf-cm (420mN-m) |
| `ldo-42sth48-2804ac-r` | 200 | 2.8 | 0.7 | 0.6 | 0.42 | https://cdn.shopify.com/s/files/1/0239/9287/files/LDO-42STH48-2804AC-R_RevA.pdf | LDO's datasheet as hosted by the reseller Filastruder; torque printed as 4.2Kgf-cm (420mN-m) |
| `ldo-42sth48-2804ah` | 200 | 2.8 | 0.7 | 0.6 | 0.42 | https://cdn.shopify.com/s/files/1/0239/9287/files/HT_LDO-42STH48-2804AH_RevA.pdf | LDO's datasheet as hosted by the reseller Filastruder; high temperature version; torque printed as 4.2Kgf-cm (420mN-m) |
| `ldo-42sth60-2004ah` | 200 | 2 | 2 | 3.3 | 0.85 | https://cdn.shopify.com/s/files/1/0239/9287/files/LDO-42STH60-2004AH_51147be9-9853-4b4e-b6fd-36fb104d4b4d.pdf | LDO's datasheet as hosted by the reseller Filastruder; high temperature version; torque printed as >= 8.5Kg-cm(0.85 Nm) |
| `ldo-42sth60-2004bhbr` | 200 | 2 | 2 | 3.3 | 0.8336 | https://github.com/LDOMotors/ldo-stepper-datasheets/blob/master/nema17%2842mm_frame%29/LDO-42STH60-2004BHBR%20RevA.pdf | motor with brake; torque printed as >=8.5Kg-cm, converted |
| `ldo-42sth60-2004mac` | 400 | 2 | 1.4 | 3 | 0.6 | https://github.com/LDOMotors/ldo-stepper-datasheets/blob/master/nema17%2842mm_frame%29/LDO-42STH60-2004MAC%20RevA.pdf | torque printed as 6.0 Kgf-cm (0.6Nm) |

## Moons (2)

| name | steps/rev | A | ohm | mH | N·m | source (read 2026-12-21) | note |
|---|---|---|---|---|---|---|---|
| `ms17ha6p4200` | 400 | 2 | 1.31 | 4 | 0.53 | https://www.moonsindustries.com/p/nema-17-high-precision-hybrid-stepper-motors/ms17ha6p4200-000004611110015926 | inductance printed as typical |
| `ms17hd6p4200` | 200 | 2 | 1.3 | 2.9 | 0.63 | https://www.moonsindustries.com/p/nema-17-standard-hybrid-stepper-motors/ms17hd6p4200-000004611110008905 | inductance printed as typical |

## Motech (11)

| name | steps/rev | A | ohm | mH | N·m | source (read 2026-12-21) | note |
|---|---|---|---|---|---|---|---|
| `mt-1701hs140a` | 200 | 1.4 | 1.9 | 2 | 0.1471 | https://www.motechmotor.com/productDetail-0104-32.html | torque printed as 1.5 kg.cm (21.0 oz.in), converted from kg.cm |
| `mt-1701hsm140a` | 400 | 1.4 | 1.9 | 2 | 0.1275 | https://www.motechmotor.com/productDetail-0104-98.html | torque printed as 1.3 kg.cm (18.0 oz.in), converted from kg.cm |
| `mt-1702hs133a` | 200 | 1.33 | 2.1 | 2.5 | 0.3138 | https://www.motechmotor.com/productDetail-0104-32.html | torque printed as 3.2 kg.cm (44.0 oz.in), converted from kg.cm |
| `mt-1702hsm133a` | 400 | 1.33 | 2.1 | 2.5 | 0.2452 | https://www.motechmotor.com/productDetail-0104-98.html | torque printed as 2.5 kg.cm (35.0 oz.in), converted from kg.cm |
| `mt-1703hs120a` | 200 | 1.2 | 3 | 6 | 0.4315 | https://www.motechmotor.com/productDetail-0104-32.html | torque printed as 4.4 kg.cm (62.0 oz.in), converted from kg.cm |
| `mt-1703hs168a` | 200 | 1.68 | 1.65 | 3.6 | 0.4315 | https://www.motechmotor.com/productDetail-0104-32.html | torque printed as 4.4 kg.cm (62.0 oz.in), converted from kg.cm |
| `mt-1703hsm168a` | 400 | 1.68 | 1.65 | 3.6 | 0.3432 | https://www.motechmotor.com/productDetail-0104-98.html | torque printed as 3.5 kg.cm (50.0 oz.in), converted from kg.cm |
| `mt-1704hs150a` | 200 | 1.5 | 2.8 | 5.5 | 0.5394 | https://www.motechmotor.com/productDetail-0104-32.html | torque printed as 5.5 kg.cm (77.0 oz.in), converted from kg.cm |
| `mt-1704hs168a` | 200 | 1.68 | 1.65 | 2.8 | 0.5394 | https://www.motechmotor.com/productDetail-0104-32.html | torque printed as 5.5 kg.cm (77.0 oz.in), converted from kg.cm |
| `mt-1704hsm168a` | 400 | 1.68 | 1.65 | 2.8 | 0.4315 | https://www.motechmotor.com/productDetail-0104-98.html | torque printed as 4.4 kg.cm (61.5 oz.in), converted from kg.cm |
| `mt-1705hs200a` | 200 | 2 | 2 | 3.3 | 0.8041 | https://www.motechmotor.com/productDetail-0104-32.html | torque printed as 8.2 kg.cm (114 oz.in), converted from kg.cm |

## StepperOnline (14)

| name | steps/rev | A | ohm | mH | N·m | source (read 2026-12-21) | note |
|---|---|---|---|---|---|---|---|
| `14hs13-0804s` | 200 | 0.8 | 6.8 | 10 | 0.18 | https://files.omc-stepperonline.com/14HS13-0804S_Full_Datasheet.pdf | NEMA 14 |
| `14hs20-1504s` | 200 | 1.5 | 2.8 | 3.8 | 0.4 | https://files.omc-stepperonline.com/14HS20-1504S_Full_Datasheet.pdf | NEMA 14 |
| `17he08-1004s` | 200 | 1 | 3.6 | 4 | 0.17 | https://files.omc-stepperonline.com/17HE08-1004S_Full_Datasheet.pdf |  |
| `17he15-1504s` | 200 | 1.5 | 2.3 | 4 | 0.42 | https://files.omc-stepperonline.com/17HE15-1504S_Full_Datasheet.pdf |  |
| `17he19-2004s` | 200 | 2 | 1.3 | 2.4 | 0.55 | https://files.omc-stepperonline.com/17HE19-2004S_Full_Datasheet.pdf |  |
| `17hm08-1204s` | 400 | 1.2 | 3 | 3 | 0.11 | https://files.omc-stepperonline.com/17HM08-1204S_Full_Datasheet.pdf |  |
| `17hm15-0904s` | 400 | 0.9 | 5.3 | 13 | 0.36 | https://files.omc-stepperonline.com/17HM15-0904S_Full_Datasheet.pdf |  |
| `17hm19-1684s` | 400 | 1.68 | 1.65 | 4.1 | 0.42 | https://files.omc-stepperonline.com/17HM19-1684S_Full_Datasheet.pdf |  |
| `17hm19-2004s` | 400 | 2 | 1.45 | 4 | 0.46 | https://files.omc-stepperonline.com/17HM19-2004S_Full_Datasheet.pdf |  |
| `17hs08-1004s` | 200 | 1 | 3.7 | 4.5 | 0.16 | https://files.omc-stepperonline.com/17HS08-1004S_Full_Datasheet.pdf |  |
| `17hs15-1504s-x1` | 200 | 1.5 | 2.3 | 4.4 | 0.45 | https://files.omc-stepperonline.com/17HS15-1504S-X1_Full_Datasheet.pdf |  |
| `17hs16-2004s1` | 200 | 2 | 1.3 | 2.6 | 0.45 | https://files.omc-stepperonline.com/17HS16-2004S1_Full_Datasheet.pdf |  |
| `17hs19-2004s1` | 200 | 2 | 1.6 | 3 | 0.59 | https://files.omc-stepperonline.com/17HS19-2004S1_Full_Datasheet.pdf |  |
| `17hs24-2104s` | 200 | 2.1 | 1.6 | 3 | 0.76 | https://files.omc-stepperonline.com/17HS24-2104S_Full_Datasheet.pdf |  |

## Names

A name is the maker's part number in lower case (LDO's own part numbers start with "LDO-"). Looking a name up ignores case, `-`, `_`, spaces and brackets.
Three motors can also be found under a second name, because LDO's own sheet names both: `ldo-42sth47-1684ac`, `ldo-42sth47-1684bc` and `ldo-42sth47-2504ac`
(the sheets say "used P/N LDO-42STH47-…" / "was LDO-42STH47-2504AC"). No other aliases were added; in particular no names from other projects' lists.

Several LDO motors appear twice under two part numbers with slightly different figures (for example `ldo-42sth40-1684ac` from LDO's repository and
`ldo-42sth38-1684ac(tim)`, which Filastruder sells as the 42STH40-1684AC). They are kept as separate entries, each with the numbers of its own sheet:
only the maker saying that two names are one part makes an alias.

## Things on the sheets worth knowing

* `ldo-42sth48-2804ah`, `-2804ac`, `-2804ac-r`: the sheets print a rated voltage of 1.4 V, which does not equal resistance × current (0.7 ohm × 2.8 A = 1.96 V). MotionCal stores resistance and current, not the rated voltage.
* `17hs19-2004s1`: the datasheet's "connection" cell reads UNIPOLAR, while its wiring table (4 leads) and the product page say bipolar.
* LDO "MIN" / "≥" torque figures are stored as the figure printed.
* The LDO repository dates from 2021; newer revisions of a sheet may differ.

## Not included, and why

* **E3D (all motors)**: E3D no longer sells motors. Its motor pages (e3d-online.com/products/motors, /high-torque-axes-motor, /slimline-motor) now show "Sorry, this product has been discontinued" (seen 2026-12-21). E3D's old wiki page names datasheet files (High Torque Axes, Slimline, Compact But Powerful, Super Whopper, …), but the wiki no longer answers, so no E3D datasheet could be read. Nothing was taken from resellers' listings.
* **Whether E3D's motors are Motech's**: not confirmed from a primary source. A reseller listing names an E3D "High Torque" motor "MT-1704HSM168RE", which follows Motech's part-number pattern (Motech's own 0.9° list has MT-1704HSM168A), but no E3D or Motech page was found that says E3D's motors are made by Motech, and the "RE" variant is not on Motech's pages. The Motech entries in the list are Motech's catalogue motors, not E3D's.
* **LDO-42STH40-1004MAH**: the sheet contradicts itself (title "0.9° HIGH TEMPERATURE", step angle row "1.8°").
* **LDO-42STH40-1004ASR**: the sheet prints no inductance.
* **LDO-42STH48-1684MAH**: only a torque-curve sheet was found (resistance, inductance and holding torque, but no rated current or step angle).
* **LDO-42STH25-1004CL200E(VRN)** (Voron V0.1 kit Z motor): the inductance is misprinted on the sheet (".0x(1±20%) mH").
* **LDO-35STH52-1504AH** (Voron V0.2 kit A/B motor): the reseller's page lists it without a datasheet link; no maker's sheet was found.
* **LDO lead-screw motors LDO-42STH34-1004CL500E, -1004CL520E, -1004L220E, -1004L450E, -1504L400E**: the sheets give a push force instead of a holding torque, two give no inductance, and one prints a torque figure that looks wrong for its size.
* **LDO geared motors (…PG5, PG5.18, PG13.7, PG19.2)** in LDO's repository: left out because the holding torque on a gearbox sheet is not the motor's own.
* **LDO shaft/connector variants not added** (not opened unless it says so): 42STH48-2504AC(S46), 42STH48-2804AH(S55), 42STH60-2004MAC(S55), 42STH60-2004MAC(RC) (read: same figures as `ldo-42sth60-2004mac`, torque printed "≥ 6.0 Kg-cm(0.6Ncm)" with a unit slip), 42STH48-2504ACS8-55, 36STH17-1004AHG and 36STH20-1004AHIG(6T) from Filastruder's pages.
* **LDO-42STH47-1684AC (TIM)** from Filastruder: read (1.65 ohm, 2.8 mH, ≥5 Kg-cm, 1.68 A, 1.8°) and not added as its own entry, because LDO's sheet for `ldo-42sth48-1684ac` says it is the same part under its older number.
* **StepperOnline 17HS13-0404S**: no datasheet at the expected address (error 404). Other StepperOnline models were simply not looked up.
* **MOONS'**: only the two models whose product pages were opened are included. The series page lists about 30 more bipolar NEMA 17 models, but without resistance and inductance.
* **Motech low-current windings** on the same two pages (MT-1701HS040A, MT-1702HS031A, MT-1703HS040A, MT-1704HS050A, MT-1702HSM031A, MT-1703HSM040A, MT-1704HSM050A; 0.31 to 0.5 A, 24 to 38.5 ohm) and the 6-lead unipolar models: left out as not used on printer axes; Motech's 1.2° and "high torque" pages were not opened.
* **The owner's printers**: the `ldo-42sth48-2804ah` of the CoreXY printer with Kalico is in the list. The motors on the Voron 0.2, the Voron 2.4 and the Mercury One.1 are not recorded anywhere, so nothing was assumed about them.

## What could not be verified

* Each value was read once, by eye, from a picture of the sheet (LDO, StepperOnline) or from the page's table (MOONS', Motech). Three StepperOnline models were cross-checked against a second page of the maker; the rest were not double-read by a second person or tool.
* Whether a maker has since revised a sheet. The date read is 2026-12-21.
* The LDO sheets hosted by Filastruder are LDO's drawings (LDO title block), but they were not compared with copies from LDO itself.
