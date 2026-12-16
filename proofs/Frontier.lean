/- Core cut identities for one query. No extra packages. -/
import Std
namespace EraSeMap

variable {V : Type} (E : V → V → Prop)
def cross (s : V → Prop) := ∃ u v, E u v ∧ ¬s u ∧ s v
def inside (s : V → Prop) := ∃ u v, E u v ∧ s u ∧ s v
def outside (s : V → Prop) := ∃ u v, E u v ∧ ¬s u ∧ ¬s v
def live (s : V → Prop) := ¬cross E s ∧ inside E s ∧ outside E s
def saved (s : V → Prop) (paid : Prop) := cross E s ∨ (paid ∧ live E s)

/-- A historical violation is implied by the cut, or has both ends in its prefix. -/
theorem past {p s : V → Prop} (h : ∀ x, p x → s x) (risk : cross E p) :
    cross E s ∨ inside E s := by
  obtain ⟨a,b,e,_,pb⟩ := risk
  by_cases ha : s a
  · exact Or.inr ⟨a,b,e,ha,h b pb⟩
  · exact Or.inl ⟨a,b,e,ha,h b pb⟩

/-- Any future violation either persists from now or is external to this cut. -/
theorem future {s t : V → Prop} (h : ∀ x, s x → t x) (risk : cross E t) :
    cross E s ∨ outside E s := by
  obtain ⟨a,b,e,ta,_⟩ := risk
  have na : ¬s a := fun sa => ta (h a sa)
  by_cases hb : s b
  · exact Or.inl ⟨a,b,e,na,hb⟩
  · exact Or.inr ⟨a,b,e,na,hb⟩

variable {s t : V → Prop} {paid : Prop}

/-- At any later unsafe boundary the compressed paid flag is exact. -/
theorem sufficient (h : ∀ x, s x → t x) (now : cross E s → paid)
    (hist : paid → cross E s ∨ inside E s) (risk : cross E t) :
    saved E s paid ↔ paid := by
  constructor
  · rintro (a | ⟨b, _⟩)
    · exact now a
    · exact b
  · intro p
    by_cases a : cross E s
    · exact Or.inl a
    · exact Or.inr ⟨p,a,(hist p).resolve_left a,(future E h risk).resolve_left a⟩

/-- The bit carried to the next live cut agrees with the entire history. -/
theorem transfer (h : ∀ x, s x → t x) (now : cross E s → paid)
    (hist : paid → cross E s ∨ inside E s) (risk : live E t) :
    saved E s paid ↔ (paid ∨ cross E t) := by
  obtain ⟨safe,_,a,b,e,na,nb⟩ := risk
  constructor
  · rintro (hx | ⟨hp,_⟩)
    · exact Or.inl (now hx)
    · exact Or.inl hp
  · intro hp
    have p := hp.resolve_right safe
    by_cases x : cross E s
    · exact Or.inl x
    · exact Or.inr ⟨p,x,(hist p).resolve_left x,a,b,e,fun i => na (h a i),fun i => nb (h b i)⟩

def rectangle := ∀ u v a b, E u v → E a b → E u b
def bipartite := ∀ u v w, E u v → E v w → False

/-- No ambiguous cut exists precisely for a rectangle of non-isolated vertices.
    The only structural hypothesis is that no endpoint is both source and sink. -/
theorem characterize (side : bipartite E) : rectangle E ↔ ∀ s, ¬live E s := by
  constructor
  · rintro rect s ⟨safe,⟨a,b,e,_,sb⟩,u,v,f,nu,_⟩
    exact safe ⟨u,b,rect u v a b f e,nu,sb⟩
  · intro no u v a b uv ab
    apply Classical.byContradiction
    intro miss
    let cut := fun z => z = b ∨ E z b
    have hb : cut b := Or.inl rfl
    have hu : ¬cut u := by
      rintro (rfl | ub)
      · exact side a u v ab uv
      · exact miss ub
    have hv : ¬cut v := by
      rintro (rfl | vb)
      · exact miss uv
      · exact side u v b uv vb
    apply no cut
    refine ⟨?_,⟨a,b,ab,Or.inr ab,hb⟩,u,v,uv,hu,hv⟩
    rintro ⟨i,j,ij,ni,hj⟩
    rcases hj with eq | jb
    · exact ni (Or.inr (eq ▸ ij))
    · exact side i j b ij jb

/-- A nonzero mixed difference rules out a sum of separate prefix and suffix costs. -/
theorem noSeparable (a b c d cost : Int) (pos : 0 < cost)
    (h00 : a + c = 0) (h01 : a + d = cost) (h10 : b + c = cost)
    (h11 : b + d = cost) : False := by omega

/-- A crossing at a future boundary creates a charge exactly once. -/
theorem charge (h : ∀ x, s x → t x) (now : cross E s → paid)
    (hist : paid → cross E s ∨ inside E s) :
    (cross E t ∧ ¬saved E s paid) ↔ (cross E t ∧ ¬paid) := by
  constructor
  · rintro ⟨r,n⟩
    exact ⟨r,fun p => n ((sufficient E h now hist r).mpr p)⟩
  · rintro ⟨r,n⟩
    exact ⟨r,fun p => n ((sufficient E h now hist r).mp p)⟩

/-- At opposite endpoints, simultaneous inversions of opposite kinds contradict
    strict separation of the two top-k sets (scores here are tie-broken ranks). -/
theorem singleDirection (oldIn oldOut newIn newOut : Int)
    (before : oldOut < oldIn) (after : newOut < newIn)
    (left : oldIn < newOut) (right : newIn < oldOut) : False := by omega

/-- Witness of necessity: at a live cut a safe and an unsafe history exist, and
    so do two continuations. Uniformly partitioning sources before sinks yields
    the safe ones; the displayed edges may be reversed to witness violation. -/
theorem witness (h : live E s) :
    ∃ u v a b, E u v ∧ E a b ∧ s u ∧ s v ∧ ¬s a ∧ ¬s b ∧ ¬E a v := by
  obtain ⟨safe,⟨u,v,e,su,sv⟩,a,b,f,na,nb⟩ := h
  exact ⟨u,v,a,b,e,f,su,sv,na,nb,fun av => safe ⟨a,v,av,na,sv⟩⟩

#print axioms charge
#print axioms singleDirection
#print axioms witness

#print axioms sufficient
#print axioms transfer
#print axioms characterize
#print axioms noSeparable
end EraSeMap

namespace EraSeMap
/-- At one common cut each available continuation can challenge just one label.
    No additive shift from the prefix can merge two distinct paid masks. -/
def delta {Q : Type} (mask : Q → Bool) : Option Q → Int
  | none => 0
  | some j => if mask j then 0 else 1

theorem distinguish {Q : Type} (x y : Q → Bool) (a b : Int)
    (same : ∀ t, a + delta x t = b + delta y t) : x = y := by
  have h : a = b := by simpa [delta] using same none
  subst b
  funext j
  have hj := same (some j)
  cases hx : x j <;> cases hy : y j <;> simp [delta, hx, hy] at hj ⊢ <;> omega

#print axioms distinguish
end EraSeMap
