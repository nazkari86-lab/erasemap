namespace EraseMapFormal.WitnessCut

/-- A registered execution survives exactly when none of its transitions is blocked. -/
def Survives (path : List Nat) (blocked : Nat → Prop) : Prop :=
  ∀ step ∈ path, ¬ blocked step

/-- Any guard set that rules out this concrete execution must hit one of its steps. -/
theorem must_hit_witness (path : List Nat) (blocked : Nat → Prop)
    (rejects : ¬ Survives path blocked) :
    ∃ step, step ∈ path ∧ blocked step := by
  classical
  exact Classical.byContradiction (fun noHit =>
    rejects (fun step onPath isBlocked => noHit ⟨step, onPath, isBlocked⟩))

/-- If the extra guards come from registered controls, one such control hits the witness. -/
theorem must_branch (path : List Nat) (controls : List (List Nat))
    (rejects : ¬ Survives path (fun step => ∃ control ∈ controls, step ∈ control)) :
    ∃ control, control ∈ controls ∧ ∃ step, step ∈ path ∧ step ∈ control := by
  obtain ⟨step, onPath, control, registered, guards⟩ :=
    must_hit_witness path (fun step => ∃ control ∈ controls, step ∈ control) rejects
  exact ⟨control, registered, step, onPath, guards⟩

end EraseMapFormal.WitnessCut
