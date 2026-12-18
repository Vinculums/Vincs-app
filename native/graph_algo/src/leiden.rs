use crate::mt::Mt;
use std::cmp::Ordering;

pub const ISOLATED: i64 = -1;
const EPS: f64 = 1e-12;

pub struct Params {
    pub resolution: f64,
    pub max_levels: usize,
    pub max_restarts: usize,
    pub compensated: bool,
}

#[derive(Clone)]
struct Level {
    off: Vec<usize>,
    nbr: Vec<usize>,
    w: Vec<f64>,
    deg: Vec<f64>,
}

impl Level {
    fn n(&self) -> usize {
        self.deg.len()
    }

    fn row(&self, v: usize) -> (&[usize], &[f64]) {
        let (a, b) = (self.off[v], self.off[v + 1]);
        (&self.nbr[a..b], &self.w[a..b])
    }
}

fn total<I: Iterator<Item = f64>>(items: I, compensated: bool) -> f64 {
    let mut s = 0.0f64;
    if !compensated {
        for x in items {
            s += x;
        }
        return s;
    }
    let mut c = 0.0f64;
    for x in items {
        let t = s + x;
        if s.abs() >= x.abs() {
            c += (s - t) + x;
        } else {
            c += (x - t) + s;
        }
        s = t;
    }
    if c != 0.0 && c.is_finite() {
        s += c;
    }
    s
}

fn gain(k_v_to: f64, k_v: f64, k_tot: f64, two_m: f64, gamma: f64) -> f64 {
    k_v_to - gamma * k_v * k_tot / two_m
}

fn digits(mut x: usize, buf: &mut [u8; 20]) -> &[u8] {
    let mut i = buf.len();
    loop {
        i -= 1;
        buf[i] = b'0' + (x % 10) as u8;
        x /= 10;
        if x == 0 {
            break;
        }
    }
    &buf[i..]
}

fn decimal_order(a: usize, b: usize) -> Ordering {
    if a == b {
        return Ordering::Equal;
    }
    let (mut ba, mut bb) = ([0u8; 20], [0u8; 20]);
    digits(a, &mut ba).cmp(digits(b, &mut bb))
}

fn compact(n: usize, off: &[usize], mut entries: Vec<(usize, f64)>) -> (Vec<usize>, Vec<usize>, Vec<f64>) {
    let mut new_off = Vec::with_capacity(n + 1);
    new_off.push(0);
    let mut nbr = Vec::with_capacity(entries.len());
    let mut w = Vec::with_capacity(entries.len());
    for v in 0..n {
        let row = &mut entries[off[v]..off[v + 1]];
        row.sort_by(|x, y| x.0.cmp(&y.0));
        let mut i = 0;
        while i < row.len() {
            let t = row[i].0;
            let mut s = 0.0f64;
            while i < row.len() && row[i].0 == t {
                s += row[i].1;
                i += 1;
            }
            nbr.push(t);
            w.push(s);
        }
        new_off.push(nbr.len());
    }
    (new_off, nbr, w)
}

fn bucket(n: usize, pairs: &[(usize, usize, f64)]) -> (Vec<usize>, Vec<(usize, f64)>) {
    let mut off = vec![0usize; n + 1];
    for &(row, _, _) in pairs {
        off[row + 1] += 1;
    }
    for v in 0..n {
        off[v + 1] += off[v];
    }
    let mut pos = off.clone();
    let mut entries = vec![(0usize, 0.0f64); pairs.len()];
    for &(row, col, w) in pairs {
        entries[pos[row]] = (col, w);
        pos[row] += 1;
    }
    (off, entries)
}

fn level0(n: usize, edges: &[(usize, usize, f64)], compensated: bool) -> Level {
    let mut pairs = Vec::with_capacity(edges.len() * 2);
    for &(a, b, w) in edges {
        pairs.push((a, b, w));
        pairs.push((b, a, w));
    }
    let (off, entries) = bucket(n, &pairs);
    let (off, nbr, w) = compact(n, &off, entries);
    let deg = (0..n)
        .map(|v| total(w[off[v]..off[v + 1]].iter().copied(), compensated))
        .collect();
    Level { off, nbr, w, deg }
}

fn dense(comm: &[usize]) -> Vec<usize> {
    let size = comm.iter().copied().max().map_or(0, |m| m + 1);
    let mut ids = vec![usize::MAX; size];
    let mut next = 0;
    comm.iter()
        .map(|&c| {
            if ids[c] == usize::MAX {
                ids[c] = next;
                next += 1;
            }
            ids[c]
        })
        .collect()
}

fn distinct(comm: &[usize]) -> usize {
    let size = comm.iter().copied().max().map_or(0, |m| m + 1);
    let mut seen = vec![false; size];
    let mut k = 0;
    for &c in comm {
        if !seen[c] {
            seen[c] = true;
            k += 1;
        }
    }
    k
}

fn move_nodes(g: &Level, comm: &mut [usize], two_m: f64, gamma: f64, rng: &mut Mt) {
    let n = g.n();
    let mut fresh = comm.iter().copied().max().map_or(0, |m| m + 1);
    let mut size = fresh.max(1);
    let mut tot = vec![0.0f64; size];
    let mut links = vec![0.0f64; size];
    let mut seen = vec![false; size];
    for v in 0..n {
        tot[comm[v]] += g.deg[v];
    }
    let mut queue: Vec<usize> = (0..n).collect();
    rng.shuffle(&mut queue);
    let mut queued = vec![true; n];
    let mut touched: Vec<usize> = Vec::new();
    let mut head = 0;
    while head < queue.len() {
        let v = queue[head];
        head += 1;
        queued[v] = false;
        let cur = comm[v];
        let (ns, ws) = g.row(v);
        for (&u, &w) in ns.iter().zip(ws) {
            let c = comm[u];
            if !seen[c] {
                seen[c] = true;
                links[c] = 0.0;
                touched.push(c);
            }
            links[c] += w;
        }
        let kv = g.deg[v];
        tot[cur] -= kv;
        let to_cur = if seen[cur] { links[cur] } else { 0.0 };
        let mut best = cur;
        let mut best_gain = gain(to_cur, kv, tot[cur], two_m, gamma);
        touched.sort_by(|&a, &b| decimal_order(a, b));
        for &c in &touched {
            if c == cur {
                continue;
            }
            let gn = gain(links[c], kv, tot[c], two_m, gamma);
            if gn > best_gain + EPS {
                best = c;
                best_gain = gn;
            }
        }
        for &c in &touched {
            seen[c] = false;
        }
        touched.clear();
        if best_gain < -EPS {
            best = fresh;
            fresh += 1;
            if best >= size {
                size = (best + 1).max(size * 2);
                tot.resize(size, 0.0);
                links.resize(size, 0.0);
                seen.resize(size, false);
            }
        }
        tot[best] += kv;
        if best != cur {
            comm[v] = best;
            for &u in ns {
                if comm[u] != best && !queued[u] {
                    queue.push(u);
                    queued[u] = true;
                }
            }
        }
    }
}

fn refine(g: &Level, comm: &[usize], two_m: f64, gamma: f64, rng: &mut Mt, compensated: bool) -> Vec<usize> {
    let n = g.n();
    let size = comm.iter().copied().max().map_or(0, |m| m + 1);
    let mut members: Vec<Vec<usize>> = vec![Vec::new(); size];
    for v in 0..n {
        members[comm[v]].push(v);
    }
    let mut keys: Vec<usize> = (0..size).filter(|&c| !members[c].is_empty()).collect();
    keys.sort_by(|&a, &b| decimal_order(a, b));
    let mut rf: Vec<usize> = (0..n).collect();
    let mut ref_tot = g.deg.clone();
    let mut to_rest = vec![0.0f64; n];
    let mut sub_out = vec![0.0f64; n];
    let mut links = vec![0.0f64; n];
    let mut seen = vec![false; n];
    let mut touched: Vec<usize> = Vec::new();
    for c in keys {
        let vs = &members[c];
        let k_c = total(vs.iter().map(|&v| g.deg[v]), compensated);
        for &v in vs {
            let (ns, ws) = g.row(v);
            to_rest[v] = total(
                ns.iter().zip(ws).filter(|(&u, _)| comm[u] == c).map(|(_, &w)| w),
                compensated,
            );
            sub_out[v] = to_rest[v];
        }
        let mut order = vs.clone();
        rng.shuffle(&mut order);
        for v in order {
            let kv = g.deg[v];
            if rf[v] != v || ref_tot[v] != kv {
                continue;
            }
            if to_rest[v] < gamma * kv * (k_c - kv) / two_m {
                continue;
            }
            let (ns, ws) = g.row(v);
            for (&u, &w) in ns.iter().zip(ws) {
                if comm[u] == c && rf[u] != v {
                    let t = rf[u];
                    if !seen[t] {
                        seen[t] = true;
                        links[t] = 0.0;
                        touched.push(t);
                    }
                    links[t] += w;
                }
            }
            touched.sort_unstable();
            let mut best: Option<usize> = None;
            let mut best_gain = 0.0f64;
            for &t in &touched {
                let kt = ref_tot[t];
                if sub_out[t] < gamma * kt * (k_c - kt) / two_m {
                    continue;
                }
                let gn = gain(links[t], kv, kt, two_m, gamma);
                if gn > best_gain + EPS {
                    best = Some(t);
                    best_gain = gn;
                }
            }
            let to_best = best.map(|t| links[t]);
            for &t in &touched {
                seen[t] = false;
            }
            touched.clear();
            if let (Some(t), Some(lt)) = (best, to_best) {
                rf[v] = t;
                ref_tot[t] += kv;
                ref_tot[v] = 0.0;
                sub_out[t] = sub_out[t] + to_rest[v] - 2.0 * lt;
            }
        }
    }
    rf
}

fn aggregate(g: &Level, rf: &[usize]) -> (Level, Vec<usize>) {
    let n = g.n();
    let mut idx = vec![usize::MAX; n];
    for &r in rf {
        idx[r] = 0;
    }
    let mut k = 0;
    for slot in idx.iter_mut() {
        if *slot == 0 {
            *slot = k;
            k += 1;
        }
    }
    let mut deg = vec![0.0f64; k];
    for v in 0..n {
        deg[idx[rf[v]]] += g.deg[v];
    }
    let mut pairs = Vec::new();
    for v in 0..n {
        let rv = idx[rf[v]];
        let (ns, ws) = g.row(v);
        for (&u, &w) in ns.iter().zip(ws) {
            let ru = idx[rf[u]];
            if ru != rv {
                pairs.push((rv, ru, w));
            }
        }
    }
    let (off, entries) = bucket(k, &pairs);
    let (off, nbr, w) = compact(k, &off, entries);
    (Level { off, nbr, w, deg }, idx)
}

fn split_and_relabel(g: &Level, assign: &[i64]) -> Vec<i64> {
    let n = g.n();
    let mut done = vec![false; n];
    let mut groups: Vec<Vec<usize>> = Vec::new();
    let mut stack = Vec::new();
    for s in 0..n {
        if assign[s] == ISOLATED || done[s] {
            continue;
        }
        let c = assign[s];
        let mut part = vec![s];
        done[s] = true;
        stack.push(s);
        while let Some(x) = stack.pop() {
            for &u in g.row(x).0 {
                if assign[u] == c && !done[u] {
                    done[u] = true;
                    part.push(u);
                    stack.push(u);
                }
            }
        }
        part.sort_unstable();
        groups.push(part);
    }
    groups.sort_by(|a, b| b.len().cmp(&a.len()).then(a[0].cmp(&b[0])));
    let mut out = vec![ISOLATED; n];
    for (i, part) in groups.iter().enumerate() {
        for &v in part {
            out[v] = i as i64;
        }
    }
    out
}

fn quality(g: &Level, two_m: f64, assign: &[i64], gamma: f64) -> f64 {
    let n = g.n();
    let size = assign.iter().copied().max().map_or(0, |m| (m + 1).max(0) as usize);
    let mut inside = vec![0.0f64; size];
    let mut tot = vec![0.0f64; size];
    let mut seen = vec![false; size];
    let mut order = Vec::new();
    for v in 0..n {
        let c = assign[v];
        if c == ISOLATED {
            continue;
        }
        let c = c as usize;
        if !seen[c] {
            seen[c] = true;
            order.push(c);
        }
        tot[c] += g.deg[v];
        let (ns, ws) = g.row(v);
        for (&u, &w) in ns.iter().zip(ws) {
            if assign[u] == c as i64 {
                inside[c] += w;
            }
        }
    }
    let mut q = 0.0f64;
    for c in order {
        q += inside[c] / two_m - gamma * (tot[c] / two_m).powf(2.0);
    }
    q
}

pub fn leiden(n: usize, edges: &[(usize, usize, f64)], seed_key: &[u32], p: &Params) -> Vec<i64> {
    let g0 = level0(n, edges, p.compensated);
    let two_m = total(g0.deg.iter().copied(), p.compensated);
    if two_m <= 0.0 || p.max_restarts == 0 {
        return vec![ISOLATED; n];
    }
    let gamma = p.resolution;
    let mut rng = Mt::from_key(seed_key);
    let mut best: Option<Vec<i64>> = None;
    let mut best_q = f64::NEG_INFINITY;
    let mut last: Vec<i64> = Vec::new();
    for _ in 0..p.max_restarts {
        let mut cur: Option<Level> = None;
        let mut wher: Vec<usize> = (0..n).collect();
        let mut comm: Vec<usize> = match &best {
            None => (0..n).collect(),
            Some(b) => (0..n)
                .map(|i| if b[i] != ISOLATED { b[i] as usize } else { n + i })
                .collect(),
        };
        for _ in 0..p.max_levels {
            let g = cur.as_ref().unwrap_or(&g0);
            comm = dense(&comm);
            move_nodes(g, &mut comm, two_m, gamma, &mut rng);
            if distinct(&comm) == g.n() {
                break;
            }
            let rf = refine(g, &comm, two_m, gamma, &mut rng, p.compensated);
            let (agg, idx) = aggregate(g, &rf);
            let mut next = vec![0usize; agg.n()];
            for v in 0..g.n() {
                next[idx[rf[v]]] = comm[v];
            }
            for x in wher.iter_mut() {
                *x = idx[rf[*x]];
            }
            comm = next;
            if agg.n() == g.n() {
                break;
            }
            cur = Some(agg);
        }
        let mut fin: Vec<i64> = (0..n).map(|i| comm[wher[i]] as i64).collect();
        for (i, slot) in fin.iter_mut().enumerate() {
            if g0.deg[i] == 0.0 {
                *slot = ISOLATED;
            }
        }
        let fin = split_and_relabel(&g0, &fin);
        let q = quality(&g0, two_m, &fin, gamma);
        if q <= best_q + EPS {
            last = fin;
            break;
        }
        best = Some(fin);
        best_q = q;
    }
    best.unwrap_or(last)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn two_triangles_split_in_two() {
        let e = [(0, 1, 1.0), (1, 2, 1.0), (0, 2, 1.0), (3, 4, 1.0), (4, 5, 1.0), (3, 5, 1.0), (2, 3, 1.0)];
        let p = Params { resolution: 1.0, max_levels: 64, max_restarts: 3, compensated: true };
        let out = leiden(7, &e, &[20_260_928], &p);
        assert_eq!(out, vec![0, 0, 0, 1, 1, 1, ISOLATED]);
    }

    #[test]
    fn decimal_order_sorts_like_str() {
        let mut v = vec![2usize, 10, 1, 100, 9, 0];
        v.sort_by(|&a, &b| decimal_order(a, b));
        assert_eq!(v, vec![0, 1, 10, 100, 2, 9]);
    }
}
