import Std

namespace EraSeMap.Domains

/- A local scenario may depend on the zone. Loss budgets are encoded by the
   types of admissible masks, with no probability or identical-zone assumption.
   The product is essential: one can pick a bad local event in EACH live zone. -/
theorem mixed {Z F : Type} {A : Z → Type} [inh : ∀ z, Nonempty (A z)]
    (alive : F → Z → Prop) (hit : ∀ z, A z → Prop) :
    (∀ f, ∀ a : (z : Z) → A z, ∃ z, alive f z ∧ hit z (a z)) ↔
    ∀ f, ∃ z, alive f z ∧ ∀ b, hit z b := by
  classical
  constructor
  · intro h f
    apply Classical.byContradiction
    intro bad
    have adversary : ∀ z, ∃ b : A z, alive f z → ¬ hit z b := by
      intro z
      by_cases live : alive f z
      · have lost : ¬ ∀ b, hit z b := fun good => bad ⟨z, live, good⟩
        obtain ⟨b, hb⟩ := Classical.not_forall.mp lost
        exact ⟨b, fun _ => hb⟩
      · exact ⟨Classical.choice (inh z), fun hz => (live hz).elim⟩
    obtain ⟨a, ha⟩ := Classical.axiomOfChoice adversary
    obtain ⟨z, l, good⟩ := h f a
    exact ha z l good
  · intro h f a
    obtain ⟨z,l,good⟩ := h f
    exact ⟨z,l,good (a z)⟩

/-- Interval-wise domination composes using the SAME summaries for every
    interval. The single-layer compression property is an explicit premise. -/
theorem compose {Z F I : Type} {A : Z → Type} [∀ z, Nonempty (A z)]
    (alive : F → Z → Prop) (hit : ∀ z, A z → I → Prop)
    (localHit : Z → I → Prop) (rootHit : I → Prop)
    (child : ∀ z i, (∀ b, hit z b i) → localHit z i)
    (thin : ∀ i, (∀ f, ∃ z, alive f z ∧ localHit z i) → rootHit i) :
    ∀ i, (∀ f, ∀ a : (z : Z) → A z, ∃ z, alive f z ∧ hit z (a z) i) → rootHit i := by
  intro i good
  apply thin i
  intro f
  obtain ⟨z, l, keep⟩ := (mixed alive (fun z b => hit z b i)).mp good f
  exact ⟨z,l,child z i keep⟩

/-- Each copied point survives independently inside every assigned live zone. -/
theorem realize {Z F P : Type} {A : Z → Type}
    (alive : F → Z → Prop) (placed : Z → P → Prop) (hit : ∀ z, A z → P → Prop)
    (spread : ∀ p f, ∃ z, alive f z ∧ placed z p)
    (child : ∀ z p, placed z p → ∀ b, hit z b p) :
    ∀ p f, ∀ a : (z : Z) → A z, ∃ z, alive f z ∧ hit z (a z) p := by
  intro p f a
  obtain ⟨z,l,keep⟩ := spread p f
  exact ⟨z,l,child z p keep (a z)⟩

/-- An injection into a hitting list from pairwise disjoint closed windows. -/
theorem obstruction {I : Type} (lo hi pick : I → Nat)
    (disjoint : ∀ i j, i ≠ j → hi i < lo j ∨ hi j < lo i)
    (meets : ∀ i, lo i ≤ pick i ∧ pick i ≤ hi i) :
    Function.Injective pick := by
  intro i j eq
  apply Classical.byContradiction
  intro different
  have := disjoint i j different
  have ai := meets i
  have aj := meets j
  omega

/-- Uniform quotas suffice to witness a growing separation. With 2q zones
    and 2q single-slot hosts each, the uniform levels each require 2 copies.
    Flattening costs 4q copies (2q lost hosts and 2q-1 additional).
    This checks the count and growth after the quota formula is applied. -/
theorem uniformGap (q : Nat) (pos : 0 < q) :
    (2*q * (2*q / 2)) / 2 = q*q ∧ (2*q * (2*q)) / (4*q) = q ∧
    (q*q) / q = q := by
  have two : 2*q / 2 = q := by omega
  rw [two]
  constructor
  · rw [Nat.mul_assoc]
    omega
  constructor
  · have p : 2*q * (2*q) = q * (4*q) := by
      rw [show 4*q = 2*(2*q) by omega, ← Nat.mul_assoc q 2, Nat.mul_comm q 2]
    rw [p,Nat.mul_div_cancel _ (by omega : 0 < 4*q)]
  · exact Nat.mul_div_cancel _ pos

#print axioms uniformGap
#print axioms mixed
#print axioms compose
#print axioms realize
#print axioms obstruction
end EraSeMap.Domains
