# Next

Goal: GnomeShell is the number one tool for deciding how to make molds and mother molds, and in which material, by size, complexity and overhangs.

Done in 0.18.0: the Mold advisor measures the model and ranks complete methods.

Done in 0.19.0: results of real molds are recorded on the Mold tab, shown beside the advice for similar models, and used to suggest limit changes.

Done in 0.20.0: mother molds for a skin not made yet, designed from the original with a planned skin thickness.

Done in 0.21.0: printed mold boxes for poured rubber: open face, one block, and two halves with a printed bed, keys, a pour opening and vents.

Done in 0.22.0: a printable build sheet for every method, with the amounts, times, order of work and parts for the loaded model.

Done in 0.23.0: two-piece brushed skins: a printed flange along an upright cut, keys, and a mother mold with room for both rubber edges. The silicone insert comes off the concrete.

Done in 0.24.0: the model's size in inches beside mm, with a unit switch next to it.

Done in 0.25.0: an estimated cost and the time until the mold is ready on every method, with prices he can replace with his own.

Done in 0.26.0: the Mold advisor shows its findings on the model (closed gaps, suggested seams and cuts, thin parts, overhang), takes them on to the tools, and measures arms and legs one by one.

Done in 0.27.0: seam cards that lean along an arm or a leg, up to level, with a warning where the mother mold would catch on one. Cards stay in place when the model is turned or sized.

Done in 0.28.0: a realistic 3D preview of the finished pieces for every method on the Mold tab, made from the loaded model with the engine's own geometry: pull apart, a cutaway, one color for each material, and a picture for the folder and the build sheet.

Done in 0.29.0: the mother mold and its test slices leave room for the flap at each seam card on a planned skin, and gap webs and printer cuts go along when the model is turned or sized.

Done in 0.30.0: the preview shows seam cards with their flaps and the build's own room for them, and compares two methods side by side.

Done in 0.30.1: Suggest a spot prefers a side where the mother mold comes off past the flap, the ones along a cut included.

Done in 0.31.0: built-in estimated prices for the mold materials, filament, release agent and sealer.

Done in 0.31.2: the Mold advisor's figures checked against the makers' own documents, with the blanks filled where a maker publishes them: times between coats, to set and to cure, working time, mix ratio, mold life and release agents.

Done in 0.32.0: the weight of the finished cast in concrete, plaster, resin or wax, without the rubber of a scanned skin, spouts, vents or an insert.

Done in 0.32.1: a hunt for bugs in the engine, the server, the updater and the phone scans, with tests for what was fixed (`engine/tests/test_server.py`, `test_photoscan.py`, `test_tools.py`).

Done in 0.33.0: the design of every screen outside the Mold tab: a layout for a phone and narrow windows, lists, check boxes and sliders in the app's own style, more room for the tools, a search through every scan instead of the newest 8, and standard terms. The rules are in `DESIGN.md`.

Done in 0.34.0: a choice of product within each mold material (`products` in `engine/mold_materials.json`), the hardness that suits the piece (`hardness` there, our judgment), and prices for fiberglass mother molds.

Done in 0.34.1: the build sheet counts mother mold pieces from the preview or the built shell, never from the cuts (a cut piece that takes the shell in two places makes two). Mother mold pieces pull apart evenly. The advisor's cut search adds a piece when a cut frees 10% of the worst piece's catching surface, down from 15%. A flat back is recognized whichever way it faces.

Done in 0.35.0: more from the results: photos (`mold result photos` in Documents, prepared by `web/photos.js`), the product used with counts by product among similar models, the planned skin thickness, and Measure again for results measured in an older way. `VERSION` in `engine/measure.py` is the version of the measurement: raise it whenever a change there gives the same model other numbers. Recorded numbers are never rewritten; new ones stand beside them. Results from before 0.34.1 count as older, because 0.34.1 changed the cut search and the flat back.

Done in 0.36.0: plaster piece molds (`engine/plaster.py`): pieces along the cuts with a set wall and keys, one printed box with dams for the pieces not poured yet, a check of every piece along its pull, and the same pieces in the preview, the panel, the build and the build sheet. A mold with a piece that catches is not built.

Done in 0.36.1: the cost of a plaster piece mold goes by the plaster of its own pieces and by the printed box and dams, once they were shown or built. Before that it is a first guess from the surface. Approved by Nick on December 27, 2026.

Done in 0.37.0: mold boxes for poured rubber: lap joints where a side or end is split for the printer (`engine/lap.py`), a bed that stands up under overhangs on the first side (`_filling` in `engine/moldbox.py`), and a pour opening placed by hand (`pour_at` in the box's choices, kept in the loaded scan's own coordinates; `frame` in the scan's info says how the model was turned and sized since). Overhang at the cut now counts what has another part of the model in its way, on both halves, after the bed's help.

Done in 0.37.1: the base of a mold box that is split for the printer lies edge to edge on the table with a glued strip in a channel over each joint (`split_base` in `engine/lap.py`), in the boxes for rubber and for plaster. Every part prints flat without supports.

Done in 0.37.2: collapsed totals that leave out release agent and sealer say so. U.S. Composites states that its resin prices include the hardener (`polyesters.html` and `prices.html`, read 2026-12-27), so fiberglass totals have it. The two-part rubbers and the troweled plastic are priced by the unit, one price for the weight of both parts.

Done in 0.38.0: overhang also counts surface hidden behind another part along the pull, in the advisor, the marks on the model, the Cuts tab, Slice automatically and two-piece skins (`Hidden` and `Catching` in `engine/mold_shell.py`, and their twin `web/hidden.js`: change both). The advisor and the Cuts tab now pick each piece's pull the same way, so the same pieces give the same percentage. A relief's thin parts are those of its figure, never the slab behind it. This raised `VERSION` to 2, so scans are measured afresh and recorded results offer to be measured again.

Done in 0.39.0: mother molds laid up by hand (`engine/handlaid.py`): real pieces over the skin with flanges, keys and bolt holes, printed shims split for the printer, a check of every piece along its pull, a panel on the Mold tab, and the same geometry and counts in the preview, the saved shims and the build sheet. A mother mold with a piece that catches is never called ready, and its shims are not saved. The estimated cost does not count the shims yet.

Done in 0.40.1: the printed divider is cut again only where that saves enough of it to be worth another part (`PART_WORTH` in `engine/flange.py`, 150 mm2, our judgment). On the test player it went from 21 parts to 5, with 19 cm2 to fill with clay instead of 12.

Done in 0.40.0: hard mother mold pieces that really come off. The Cuts tab names the pieces that would hook behind the model and how deep (`Hold` in `engine/mold_shell.py`), and the shell leaves a hollow behind an arm or a leg that flat cuts cannot free (`engine/room.py`). A hand-laid shell gets the same as clay over the skin, filled before it is laid up, so it can be made instead of being refused. The flange fills a closed gap the seam runs across. The preview marks air pockets with no vent and shows the gap webs a two-piece skin needs.

In order:

1. **Two-piece skins, checked at the bench.** Print a flange, brush both halves and pour a cast. Set the squeeze on the rubber edges, the key size and the gap to the model from results instead of judgment, and correct the order of work. Then: a parting line that steps or leans to follow the shape, more than one seam for skins that need three pieces, and the overhang on the Cuts tab counting the rubber edges too (now only the build says when a piece catches on them).
2. **Plaster piece molds, checked at the bench.** Print, pour and cast one; none has been made yet. All of these are our judgment, to set from results: the 40 mm wall, keys 16 mm across, the 6 mm dam and its 0.5 mm gap to the original, and the 0.1 mm a piece may catch and still count as free (under Limits); and in `engine/plaster.py` the key's depth, taper and room, the slots that hold a dam, the windows, and the order of work. A web search quotes USG's ceramics guide (IG526) with at least 1-1/2 in (38 mm) for casting molds; that guide could not be opened, so read it before it goes in as a fact. Then: an outside that follows the shape to save weight, loose cores for closed gaps, a check for air caught under overhangs in each pour, and cuts chosen so that no piece catches at all instead of the least overhang.
3. **Hand-laid mother molds, checked at the bench.** Print the shims for something small, lay up a shell and cast in it; none has been made yet. All of these are our judgment, to set from results: the 50 mm flange from the skin out, the 4 mm shim and its 0.5 mm gap to the skin (on top of the skin's extra clearance), keys 14 mm across, 7 mm bolt holes at least 100 mm apart, the 0.5 mm a piece may catch and still count as free, plaster bandage 6 mm thick, plaster with fiber 20 mm and fiberglass 4 layers (all under Limits); and in `engine/handlaid.py` the point that marks a hole, the room for a nut, and the order of work. A web search quotes Smooth-On's tutorials with clay shims 2 to 3 in high (51 to 76 mm), about 3/8 in for a support shell, and drywall screws through the edges; smooth-on.com could not be opened from the cloud, so read those pages before any of it goes in as a fact. Then: feet or clips that hold the shims without clay, a label printed on each shim, a rim to stand the shell on for the cast, and a shell for an insert.
4. **Overhang counting and limits, checked against real molds.** Checked on five real scans on 2026-12-27 (0.34.1 against 0.39.0). Lifted straight off, the figure rose from 30 to 36% to 40 to 57%. After the advised cuts: Olmec 0.3 to 0.14% (4 pieces), Hippo 4.7 to 6.35% (6), Sunflower 6.59 to 7.42% (6), Football player 7.4% (5) to 8.53% (6), Raphael 13.17% (6) to 23.95% (4; six pieces would reach 22.78%, too little gain for the cut rule). Raphael's saved six-piece layout catches 24.75% (13.7% before). Hippo's mother mold changed from printed to troweled plastic, because 6.35% is over `print_overhang`. A ray check found the newly counted surface truly blocked, in the advised pieces nearly all by a part within 50 mm, so no code was changed. Straight off, much of it is blocked from farther away (13% of the surface on the Football player), where a mold could be tipped clear in practice. The Cuts tab and the advisor agree to 0.01 on the same pieces, except on an original with a planned skin: the Cuts tab counts on the outside of the skin and the advisor on the bare scan (Football player, same saved layout: 7.1% and 8.8%). Decide whether the advisor should count on the skin too. Still open: confirm with real molds the limits (`rigid_ok` 0.5%, `thin_skin_overhang` 2%, `rigid_max` 3%, `print_overhang` 5%), left as they were by our judgment, and whether a mother mold at 24% overhang (Raphael) should still read as suited. The cut search rule (`CUT_GAIN` in `engine/measure.py`, 10%) is still our judgment too: confirm both with real molds. It was 15% until 0.34.1, where one real figure stayed at two pieces (17.7% catching) and 10% finds six (13.2%, close to the 13.7% of the layout made by hand). On the six test shapes tried, any value from 5% to 20% gives the same cuts, with the old number and the new one. The 2 mm a rigid piece can be eased past something (`FLEX_MM` in `engine/mold_shell.py`) is our judgment: confirm it with a real shell, and how well the hollow behind an arm fills with thickened rubber, or the undercut with clay.
5. **Finish the prices and times.** Built-in prices (0.31.0, read 2026-12-27) are in `engine/mold_prices.json`; read them again from time to time. Times come from the `recoat` and `cure` facts. Not priced: NaturForm 74, RL-451-80 and RL-461 latex (no seller's price found), the glass fiber that goes into Hydrocal FGR 95 and the silicone for an insert. Since 0.31.1 both are listed and mark the total incomplete; price them once a product and, for the fiber, a ratio are published. The estimate before a build leaves out the little filament for an insert holder, insert mold and seam cards. Still unknown: plaster bandage amounts, how many layers of mat a fiberglass shell needs (4 is our judgment, under Limits), how much release agent and sealer a mold takes, and how long a plaster piece mold takes to dry, a fiberglass shell's cure, latex hardness and mold life (no maker publishes these). Pottery Plaster has one size only (50 lb). Check the filament estimate against a sliced plate.
6. **More from the results, next steps.** A scan that was sized or turned after its result was recorded cannot be measured again: keep the prepared model with the result if that turns out to happen often. Let the counts by product weigh in the order of products once there are enough real results. A photo on the build sheet.
7. **Planned skins, checked against real ones.** Compare a brushed skin with the thickness that was planned, and set the 0.5 mm extra clearance from results instead of judgment. The planned thickness is recorded with each result since 0.35.0: compare it with the thickness typed in. Thicker spots by hand (a filled undercut). Try a shell with room for a seam card's flap on a real skin.
8. **Mold boxes, checked against a real pour.** Print and pour one of each kind, and set the joint room, printed wall and brace depth from results instead of judgment. New in 0.37.0 and also our judgment until then: the overlap of a split wall (4 times the wall, 20 mm at least), its outer layer (40% of the wall) and the 0.1 mm for glue, all at the top of `engine/lap.py`; the thinnest filling under an overhang (3 mm, `FIN`), and how much of a pour opening has to meet the model (a word under 75%, refused under 35%, `THROAT`), both in `engine/moldbox.py`. Since 0.37.1 also the strips over the joints of a split base: 24 mm to either side (4 times the 6 mm plate) and at least 2 mm thick where the original sinks in (`STRIP_MIN`, in `engine/lap.py`). A base too small for strips, or one where no joint gets past the pour plug, is still cut the old way with pegs; so are the bed and the dams.
9. **Build sheets, checked at the bench.** Follow one for each kind of mold and correct the order of work, which is judgment for brushed skins, hand-laid mother molds and plaster pieces.
10. **Preview, next steps.** Skins in more than two pieces with edges and keys, once the flange can do them. A slit skin that bends open as a whole, instead of parting at its lips. A comparison picture on the build sheet. A picture on the build sheet without opening the preview first. The pieces a printer split makes, with their pegs.
11. **Design, next steps.** The same wording pass on the Mold tab, its build sheet and the advisor's own texts. Nick: choose a printer icon for the send buttons.
