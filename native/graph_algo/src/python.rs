use crate::leiden::{leiden as run, Params, ISOLATED};
use pyo3::prelude::*;
use pyo3::types::PyDict;
use std::collections::HashMap;

fn intern(names: &mut Vec<String>, index: &mut HashMap<String, usize>, s: String) -> usize {
    if let Some(&i) = index.get(&s) {
        return i;
    }
    let i = names.len();
    index.insert(s.clone(), i);
    names.push(s);
    i
}

#[pyfunction]
#[allow(clippy::too_many_arguments)]
fn leiden<'py>(
    py: Python<'py>,
    nodes: &Bound<'py, PyAny>,
    edges: &Bound<'py, PyAny>,
    resolution: f64,
    seed_key: Vec<u32>,
    max_levels: usize,
    max_restarts: usize,
    compensated: bool,
) -> PyResult<Bound<'py, PyDict>> {
    let mut names: Vec<String> = Vec::new();
    let mut index: HashMap<String, usize> = HashMap::new();
    for item in nodes.try_iter()? {
        let item = item?;
        if item.is_truthy()? {
            let s: String = item.extract()?;
            intern(&mut names, &mut index, s);
        }
    }
    let mut raw: Vec<(usize, usize, f64)> = Vec::new();
    for e in edges.try_iter()? {
        let e = e?;
        let a = e.get_item(0)?;
        let b = e.get_item(1)?;
        let mut w = 1.0f64;
        if e.len()? > 2 {
            let x = e.get_item(2)?;
            if !x.is_none() {
                w = x.extract()?;
            }
        }
        if !a.is_truthy()? || !b.is_truthy()? {
            continue;
        }
        let sa: String = a.extract()?;
        let sb: String = b.extract()?;
        if sa == sb || w <= 0.0 {
            continue;
        }
        let ia = intern(&mut names, &mut index, sa);
        let ib = intern(&mut names, &mut index, sb);
        raw.push((ia, ib, w));
    }
    let n = names.len();
    let mut perm: Vec<usize> = (0..n).collect();
    perm.sort_by(|&x, &y| names[x].cmp(&names[y]));
    let mut rank = vec![0usize; n];
    for (r, &old) in perm.iter().enumerate() {
        rank[old] = r;
    }
    let edges: Vec<(usize, usize, f64)> = raw.iter().map(|&(a, b, w)| (rank[a], rank[b], w)).collect();
    let params = Params { resolution, max_levels, max_restarts, compensated };
    let labels = py.detach(|| run(n, &edges, &seed_key, &params));
    let groups = labels.iter().copied().max().map_or(0, |m| (m + 1).max(0) as usize);
    let mut by: Vec<Vec<usize>> = vec![Vec::new(); groups];
    let out = PyDict::new(py);
    for (r, &l) in labels.iter().enumerate() {
        if l == ISOLATED {
            out.set_item(&names[perm[r]], ISOLATED)?;
        } else {
            by[l as usize].push(r);
        }
    }
    for (l, members) in by.iter().enumerate() {
        for &r in members {
            out.set_item(&names[perm[r]], l)?;
        }
    }
    Ok(out)
}

#[pymodule]
fn vinc_graph_algo(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(leiden, m)?)?;
    Ok(())
}
