# Next

Goal: GnomeShell is the number one tool for deciding how to make molds and mother molds, and in which material, by size, complexity and overhangs.

Done in 0.18.0: the Mold advisor measures the model and ranks complete methods.

Done in 0.19.0: results of real molds are recorded on the Mold tab, shown beside the advice for similar models, and used to suggest limit changes.

In order:

1. **Read the full data sheets.** The facts in `engine/mold_materials.json` were read from search excerpts of the makers' pages. Open each source, confirm the value, set `how` to `data sheet`, and fill the blanks: latex hardness, elongation, tear strength and castings per mold; plaster bandage and fiberglass thickness; wax and slip density.
2. **Mold boxes for poured rubber.** Build a printable box around the model with the right rubber wall, a base to hold the original down, and the amount to pour. Open-face for reliefs first, then the one-piece block, then two halves with keys.
3. **Geometry for two-piece skins.** A parting line around the model and a printed flange to brush both halves against, with keys, matched to the mother mold's cuts.
4. **Mother molds for a skin not made yet.** Offset the model by the planned skin thickness, so the shell can be designed from the original and not only from a scan of the finished skin.
5. **Plaster piece molds.** Turn the cuts into pieces with keys, wall thickness and printed dams to pour against, and check each piece against the pull it needs.
6. **Hand-laid mother molds.** Parting lines and printed shims for plaster, troweled plastic and fiberglass shells.
7. **A printable build sheet.** One page per method: materials, amounts, coats, drying times, seams, release agents, and the order of the work.
8. **Better measurements.** Overhang that also counts parts hidden behind other parts after every cut, stretch limb by limb instead of from the summed outline, and thickness that ignores a relief's own backing.
9. **His own prices.** A price per kilogram or gallon he can type in, and the cost of each method from it. No prices until he does.
10. **More from the results.** Photos with a result, and advice that counts the person's own product names. When a measurement is changed in the app, measure the scans behind old results again, so old and new numbers can be compared.
