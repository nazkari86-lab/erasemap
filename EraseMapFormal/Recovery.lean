import EraseMapFormal.RSE

namespace EraSeMap.Recovery

/-- Recovery keeps precisely the observed records whose subjects have no supplied tombstone. -/
def recover (subjectOf : Record → Subject) (tombstones : Subject → Prop)
    (observed : Record → Prop) : Record → Prop :=
  fun record => observed record ∧ ¬ tombstones (subjectOf record)

/-- The observation must agree record by record with the authenticated archive. -/
theorem recovery_preserves_exact_retained_subset
    (subjectOf : Record → Subject) (tombstones : Subject → Prop)
    (observed archived : Record → Prop)
    (observedExact : ∀ record, observed record ↔ archived record) (record : Record) :
    recover subjectOf tombstones observed record ↔
      archived record ∧ ¬ tombstones (subjectOf record) :=
  and_congr (observedExact record) Iff.rfl

/-- Extending the ledger can only shrink the recovered subset of a fixed backup. -/
theorem extended_ledger_monotone_safety
    (subjectOf : Record → Subject) (tombstones extended : Subject → Prop)
    (includes : ∀ subject, tombstones subject → extended subject)
    (observed : Record → Prop) (record : Record)
    (recovered : recover subjectOf extended observed record) :
    recover subjectOf tombstones observed record :=
  ⟨recovered.1, fun deleted => recovered.2 (includes _ deleted)⟩

def hasDeletedRecord (subjectOf : Record → Subject) (tombstones : Subject → Prop)
    (state : Record → Prop) : Prop :=
  ∃ record, state record ∧ tombstones (subjectOf record)

/-- Each replay replaces the state with the filtered contents of an observed backup. -/
def replayStep (subjectOf : Record → Subject) (tombstones : Subject → Prop) :
    (Record → Prop) → (Record → Prop) → Prop :=
  fun _ next => ∃ observed, next = recover subjectOf tombstones observed

/-- A fixed ledger preserves absence from a safe initial state across any modeled replays. -/
theorem replay_no_resurrection
    (subjectOf : Record → Subject) (tombstones : Subject → Prop)
    {initial state : Record → Prop}
    (initialSafe : ¬ hasDeletedRecord subjectOf tombstones initial)
    (reachable : RSE.Reachable (replayStep subjectOf tombstones) initial state) :
    ¬ hasDeletedRecord subjectOf tombstones state := by
  refine RSE.registered_reachable_safe (hasDeletedRecord subjectOf tombstones)
    (replayStep subjectOf tombstones) ?_ initialSafe reachable
  intro _ _ _ transition residual
  obtain ⟨observed, rfl⟩ := transition
  obtain ⟨_, present, deleted⟩ := residual
  exact present.2 deleted

/-- A backup record returns from an empty state if its deletion is missing from the ledger. -/
theorem omitted_tombstone_allows_resurrection :
    let authoritative : Bool → Prop := fun subject => subject = true
    let supplied : Bool → Prop := fun _ => False
    let initial : Bool → Prop := fun _ => False
    let observed : Bool → Prop := fun record => record = true
    authoritative true ∧ ¬ supplied true ∧
      ¬ hasDeletedRecord id authoritative initial ∧
      RSE.Reachable (replayStep id supplied) initial (recover id supplied observed) ∧
      hasDeletedRecord id authoritative (recover id supplied observed) := by
  refine ⟨rfl, fun impossible => impossible, ?_, ?_, ?_⟩
  · rintro ⟨_, present, _⟩
    exact present
  · exact RSE.Reachable.tail RSE.Reachable.refl ⟨fun record => record = true, rfl⟩
  · exact ⟨true, ⟨rfl, fun impossible => impossible⟩, rfl⟩

end EraSeMap.Recovery
