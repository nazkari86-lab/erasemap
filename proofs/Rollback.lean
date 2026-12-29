import Std

/- After discarding j complete servers a recoverable step must have
   r = f+1-j witnesses among the remaining files. In time order, every
   interval of r consecutive file indices contains a rank sampled at r,2r,3r,...
   All ranks here start at one. -/
namespace EraSeMap

theorem fewerServers (w f j : Nat) (h : f < w) (hj : j ≤ f) :
    f+1-j ≤ w-j ∧ 0 < f+1-j := by omega

theorem hitsCheckpoint (a b r : Nat) (hr : 0 < r) (h : a+r ≤ b) :
    ∃ k : Nat, 0 < k ∧ k ≤ b/r ∧ a < k*r ∧ k*r ≤ b := by
  have upper := Nat.div_mul_le_self b r
  have next := Nat.mod_lt b hr
  have split := Nat.mod_add_div b r
  rw [Nat.mul_comm r (b/r)] at split
  refine ⟨b/r, ?_, Nat.le_refl _, ?_, upper⟩
  · apply Nat.pos_of_ne_zero
    intro hz
    have eq : b/r = 0 := by omega
    rw [eq] at split
    rw [Nat.zero_mul, Nat.add_zero] at split
    omega
  · omega

/-- Sorted one-based times. At most m sampled positions suffice even
    when a different set of servers is down at each request. -/
theorem dominates (time : Nat → Nat) (mono : ∀ i j, i ≤ j → time i ≤ time j)
    (a b n m r : Nat) (hr : 0 < r) (span : a + r ≤ b)
    (within : b ≤ n) (limit : n/r ≤ m) :
    ∃ k, 0 < k ∧ k ≤ m ∧ time (a+1) ≤ time (k*r) ∧ time (k*r) ≤ time b := by
  obtain ⟨k,hk,hw,lo,hi⟩ := hitsCheckpoint a b r hr span
  exact ⟨k,hk,Nat.le_trans hw (Nat.le_trans (Nat.div_le_div_right within) limit),
    mono _ _ lo,mono _ _ hi⟩

/-- Within one server at most m slots are assigned successively. -/
theorem distinctReplicas (a b m : Nat) (ha : a < b) (hb : b < a + m) :
    a % m ≠ b % m := by
  intro he
  have sa := Nat.mod_add_div a m
  have sb := Nat.mod_add_div b m
  rw [he] at sa
  by_cases h : b/m ≤ a/m
  · have := Nat.mul_le_mul_left m h
    omega
  · have h' : a/m + 1 ≤ b/m := by omega
    have t := Nat.mul_le_mul_left m h'
    rw [Nat.mul_add, Nat.mul_one] at t
    omega

/-- Marginal gain when a checkpoint is appended after the previous one. -/
theorem marginalGain (a t w : Nat) (h : a ≤ t) :
    a*w + (t-a)*w = t*w := by
  rw [← Nat.add_mul, Nat.add_sub_of_le h]


/-- Number of slots usable with at most one copy of each of m points per server. -/
def usable (m : Nat) (bs : List Nat) := (bs.map (min m)).sum

theorem usableTotal (m : Nat) (bs : List Nat) : usable m bs ≤ bs.sum := by
  induction bs with
  | nil => simp [usable]
  | cons b bs ih =>
    change min m b + usable m bs ≤ b + bs.sum
    exact Nat.add_le_add (Nat.min_le_right m b) ih

theorem smallQuotas (m : Nat) (bs : List Nat) (h : ∀ b ∈ bs, b ≤ m) :
    usable m bs = bs.sum := by
  unfold usable
  rw [List.map_congr_left (f := min m) (g := id) (fun b hb => Nat.min_eq_right (h b hb))]
  simp

/-- A slot inequality for each possible number of discarded servers. -/
def limits (bs : List Nat) (r m : Nat) : Prop :=
  ∀ j, j < r → (r-j)*m ≤ (bs.drop j).sum

/-- The family of all quota inequalities is necessary and sufficient for
    enough capped slots. This also covers r=0, r > number of servers and m=0. -/
theorem usableCapacity (bs : List Nat) (r m : Nat)
    (sorted : bs.Pairwise (· ≥ ·)) :
    r*m ≤ usable m bs ↔ limits bs r m := by
  induction bs generalizing r with
  | nil =>
    cases r with
    | zero => simp [limits]
    | succ n =>
      constructor
      · intro h j hj
        simp [usable, Nat.succ_mul] at h
        simp [show m = 0 by omega]
      · intro h
        simpa [usable] using h 0 (Nat.succ_pos n)
  | cons b bs ih =>
    obtain ⟨head, tail⟩ := List.pairwise_cons.mp sorted
    cases r with
    | zero => simp [limits]
    | succ n =>
      constructor
      · intro bound j hj
        have all := Nat.le_trans bound (usableTotal m (b::bs))
        cases j with
        | zero => simpa using all
        | succ i =>
          change (n+1)*m ≤ min m b + usable m bs at bound
          rw [Nat.succ_mul] at bound
          have lower := Nat.min_le_left m b
          have left := (ih n tail).mp (by omega)
          simpa using left i (by omega)
      · intro h
        by_cases hb : m ≤ b
        · have rest : limits bs n m := by
            intro j hj
            simpa using h (j+1) (by omega)
          have left := (ih n tail).mpr rest
          change (n+1)*m ≤ min m b + usable m bs
          rw [Nat.succ_mul, Nat.min_eq_left hb]
          omega
        · have allsmall : ∀ x ∈ b::bs, x ≤ m := by
            intro x hx
            rcases List.mem_cons.mp hx with eq | mem
            · omega
            · exact Nat.le_trans (head x mem) (by omega)
          rw [smallQuotas m (b::bs) allsmall]
          simpa using h 0 (Nat.succ_pos n)

/-- Closed form of the capacity test, including the floor for every tail.
    Put r = f+1. Feasible m are precisely those below all the displayed bounds. -/
theorem quotaFormula (bs : List Nat) (r m : Nat)
    (sorted : bs.Pairwise (· ≥ ·)) :
    r*m ≤ usable m bs ↔ ∀ j, j < r → m ≤ (bs.drop j).sum / (r-j) := by
  rw [usableCapacity bs r m sorted]
  unfold limits
  constructor
  · intro h j hj
    rw [Nat.le_div_iff_mul_le (by omega), Nat.mul_comm]
    exact h j hj
  · intro h j hj
    rw [Nat.mul_comm]
    exact (Nat.le_div_iff_mul_le (by omega)).mp (h j hj)

/-- Slot i of the global sequence belongs to a single capped server block. -/
def assigned (bs : List Nat) (m i s : Nat) : Prop :=
  s < bs.length ∧ usable m (bs.take s) ≤ i ∧
  i < usable m (bs.take s) + min m (bs[s]?.getD 0)

theorem locateSlot (bs : List Nat) (m i : Nat) (ok : i < usable m bs) :
    ∃ s, assigned bs m i s := by
  induction bs generalizing i with
  | nil => simp [usable] at ok
  | cons b bs ih =>
    change i < min m b + usable m bs at ok
    by_cases hb : i < min m b
    · exact ⟨0, by simp [assigned, usable, hb]⟩
    · obtain ⟨s, hs, lo, hi⟩ := ih (i - min m b) (by omega)
      refine ⟨s+1, ?_, ?_, ?_⟩
      · simp [hs]
      · rw [List.take_succ_cons]
        change min m b + usable m (bs.take s) ≤ i
        omega
      · rw [List.take_succ_cons]
        change i < min m b + usable m (bs.take s) + min m (bs[s]?.getD 0)
        omega

/-- Cyclic assignment puts the k-th and l-th copy of any point on
    different servers, without assumptions about the order of the quotas. -/
theorem separateCopies (bs : List Nat) (m x k l s : Nat)
    (hx : x < m) (hl : k < l)
    (a : assigned bs m (x + k*m) s) (b : assigned bs m (x + l*m) s) : False := by
  have step := Nat.mul_le_mul_right m hl
  change (k+1)*m ≤ l*m at step
  rw [Nat.succ_mul] at step
  have lo := a.2.1
  have hi := b.2.2
  have cap := Nat.min_le_left m (bs[s]?.getD 0)
  have : 0 < m := by omega
  omega

theorem cyclicPlan (bs : List Nat) (r m : Nat)
    (sorted : bs.Pairwise (· ≥ ·))
    (bound : ∀ j, j < r → m ≤ (bs.drop j).sum / (r-j)) :
    ∀ x, x < m → ∃ place : Fin r → Nat,
      (∀ k, assigned bs m (x + k.val*m) (place k)) ∧
      (∀ k l, k.val < l.val → place k ≠ place l) := by
  intro x hx
  have ok := (quotaFormula bs r m sorted).mpr bound
  have slots : ∀ k : Fin r, ∃ s, assigned bs m (x + k.val*m) s := by
    intro k
    have step := Nat.mul_le_mul_right m k.isLt
    change (k.val+1)*m ≤ r*m at step
    rw [Nat.succ_mul] at step
    exact locateSlot bs m _ (by omega)
  let place := fun k => Classical.choose (slots k)
  have mem := fun k => Classical.choose_spec (slots k)
  refine ⟨place, mem, ?_⟩
  intro k l kl eq
  have first : assigned bs m (x + k.val*m) (place k) := mem k
  rw [eq] at first
  exact separateCopies bs m x k.val l.val (place l) hx kl first (mem l)

/-- A single downsampled list (independent of the request) works for
    every protected, nonempty interval after discarding a chosen server prefix. -/
theorem sampledList (time : Nat → Nat) (mono : ∀ i j, i ≤ j → time i ≤ time j)
    (n r m : Nat) (hr : 0 < r) (limit : n/r ≤ m) :
    ∃ points : Nat → Nat, ∀ g t,
      (∃ a b : Nat, a+r ≤ b ∧ b ≤ n ∧ g ≤ time (a+1) ∧ time b ≤ t) →
      ∃ k, 0 < k ∧ k ≤ m ∧ g ≤ points k ∧ points k ≤ t := by
  refine ⟨fun k => time (k*r), ?_⟩
  rintro g t ⟨a, b, span, within, start, stop⟩
  obtain ⟨k, p, q, low, high⟩ := dominates time mono a b n m r hr span within limit
  exact ⟨k,p,q,Nat.le_trans start low,Nat.le_trans high stop⟩
end EraSeMap
#print axioms EraSeMap.fewerServers
#print axioms EraSeMap.hitsCheckpoint
#print axioms EraSeMap.dominates
#print axioms EraSeMap.distinctReplicas
#print axioms EraSeMap.marginalGain
#print axioms EraSeMap.usableTotal
#print axioms EraSeMap.smallQuotas
#print axioms EraSeMap.usableCapacity
#print axioms EraSeMap.quotaFormula
#print axioms EraSeMap.locateSlot
#print axioms EraSeMap.separateCopies
#print axioms EraSeMap.cyclicPlan
#print axioms EraSeMap.sampledList
