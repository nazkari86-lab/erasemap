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

end EraSeMap
#print axioms EraSeMap.fewerServers
#print axioms EraSeMap.hitsCheckpoint
#print axioms EraSeMap.dominates
#print axioms EraSeMap.distinctReplicas
#print axioms EraSeMap.marginalGain
