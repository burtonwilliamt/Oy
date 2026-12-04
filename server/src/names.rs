//! Name rules (spec 2.2): patterns no new username may hold (smut, slurs), in any spelling: `p0rn`, `P_O_R_N`,
//! `PornAnime`, `pooorn`. A name that matches one is refused as a reserved name is, `409`, never saying why.
//!
//! They are reserved names of another kind (`name_reserved.kind`, synced; `exact` the names reserved by skeleton as
//! before): `contains` anywhere in the name, `word` a whole word of it or the whole name only (`ass`: `kick_ass`,
//! `KickAss`, `a_s_s`, never `classic` or `Bassam`), `allow` a word that excuses what the others find inside it
//! (`scunthorpe`). A rule's row keeps its folded pattern in `spelling` and its line (`porn`, `=ass`, `+scunthorpe`)
//! as its key in `skeleton`: lower case, never a skeleton (those are upper case), so a hub from before rules never
//! takes one for a reserved name. The operator manages them with the reserved names (admin page); the seed list is
//! `server/names/rules.txt`, imported once (`oy names import`, or the admin page).
//!
//! A rules line is a pattern, `=` first for a word, `+` first for an allowed word; `#` starts a comment, `[en]` the
//! note (reason) of the lines after it.
//!
//! Folding, of names and patterns alike: NFKD without marks, lower case, `ß` → ss and the like; leetspeak digits in a
//! word (`0` o, `1` i or l, `3` e, `4` a, `5` s, `7` t, `8` b, `9` g; at most three in a row, next to a letter, so
//! `Tim2455` keeps its number); `vv` → w. Anything else (`_`, other digits, emoji) separates words, as does a capital
//! after a small letter (`PornAnime`). Repeats collapse: each letter of a pattern matches a run of it (`fuck` finds
//! `fuuuck`), a doubled one a run of two or more (`boob` never finds `bob`).

use regex::Regex;
use std::sync::{Arc, Mutex};
use unicode_normalization::char::is_combining_mark;
use unicode_normalization::UnicodeNormalization;

/// The longest pattern, in bytes.
pub const PATTERN_MAX: usize = 100;
/// The longest reason, in characters.
pub const REASON_MAX: usize = 200;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub enum Kind {
    /// Anywhere in the name, its separators taken out.
    Contains,
    /// A whole word of the name, or the whole name.
    Word,
    /// An allowed word: what the others find inside it is no match.
    Allow,
}

impl Kind {
    pub const ALL: [Kind; 3] = [Kind::Contains, Kind::Word, Kind::Allow];

    pub fn name(self) -> &'static str {
        match self {
            Kind::Contains => "contains",
            Kind::Word => "word",
            Kind::Allow => "allow",
        }
    }

    pub fn parse(text: &str) -> Option<Kind> {
        Kind::ALL.into_iter().find(|kind| kind.name() == text)
    }

    /// Its mark in a rules line.
    pub fn mark(self) -> &'static str {
        match self {
            Kind::Contains => "",
            Kind::Word => "=",
            Kind::Allow => "+",
        }
    }
}

/// A rule as stored: its kind and folded pattern (its key), and why.
#[derive(Debug, Clone, PartialEq, Eq, PartialOrd, Ord)]
pub struct Rule {
    pub kind: Kind,
    pub pattern: String,
    pub reason: Option<String>,
}

impl Rule {
    /// A rules line (`porn`, `=ass`, `+scunthorpe`, its pattern folded) with this reason. `None`: no rule (a
    /// pattern without letters or too long).
    pub fn parse(line: &str, reason: Option<String>) -> Option<Rule> {
        let line = line.trim();
        let (kind, pattern) = match line.as_bytes().first()? {
            b'=' => (Kind::Word, &line[1..]),
            b'+' => (Kind::Allow, &line[1..]),
            _ => (Kind::Contains, line),
        };
        if pattern.len() > PATTERN_MAX {
            return None;
        }
        let pattern = fold_pattern(pattern);
        (!pattern.is_empty()).then_some(Rule { kind, pattern, reason })
    }

    /// The rule as a rules line, its key in `name_reserved.skeleton`.
    pub fn line(&self) -> String {
        format!("{}{}", self.kind.mark(), self.pattern)
    }
}

/// A rules file: a rule per line (`Rule::parse`), `#` a comment, `[GROUP]` the reason of the lines after it (a
/// language: `[en]`, `[ja]`). The first wrong line is the error, with its number.
pub fn parse_file(text: &str) -> Result<Vec<Rule>, String> {
    let mut rules = Vec::new();
    let mut group: Option<String> = None;
    for (n, line) in text.lines().enumerate() {
        let line = line.split('#').next().unwrap_or_default().trim();
        if line.is_empty() {
            continue;
        }
        if let Some(name) = line.strip_prefix('[').and_then(|l| l.strip_suffix(']')) {
            group = Some(name.trim().chars().take(REASON_MAX).collect()).filter(|g: &String| !g.is_empty());
            continue;
        }
        let rule = Rule::parse(line, group.clone()).ok_or_else(|| format!("line {}: not a pattern: {line}", n + 1))?;
        rules.push(rule);
    }
    rules.sort();
    rules.dedup_by(|a, b| a.kind == b.kind && a.pattern == b.pattern);
    Ok(rules)
}

// ---- folding ----

/// A name folded: `joined` its letters only, `words` its words joined by `_`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Folded {
    pub joined: String,
    pub words: String,
}

/// A letter's fold, after NFKD and without marks: lower case, and the Latin letters that do not decompose by their
/// usual spelling. `None`: no letter.
fn letter(c: char) -> Option<&'static str> {
    const TABLE: &[(char, &str)] = &[
        ('ß', "ss"),
        ('ẞ', "ss"),
        ('æ', "ae"),
        ('Æ', "ae"),
        ('œ', "oe"),
        ('Œ', "oe"),
        ('ø', "o"),
        ('Ø', "o"),
        ('ł', "l"),
        ('Ł', "l"),
        ('đ', "d"),
        ('Đ', "d"),
        ('ð', "d"),
        ('Ð', "d"),
        ('þ', "th"),
        ('Þ', "th"),
        ('ı', "i"),
        ('ŋ', "n"),
        ('Ŋ', "n"),
        ('ħ', "h"),
        ('Ħ', "h"),
        ('ĸ', "k"),
        ('ſ', "s"),
        ('ƒ', "f"),
    ];
    const LOWER: [&str; 26] = [
        "a", "b", "c", "d", "e", "f", "g", "h", "i", "j", "k", "l", "m", "n", "o", "p", "q", "r", "s", "t", "u", "v",
        "w", "x", "y", "z",
    ];
    if c.is_ascii_alphabetic() {
        return Some(LOWER[(c.to_ascii_lowercase() as u8 - b'a') as usize]);
    }
    TABLE.iter().find(|(from, _)| *from == c).map(|(_, to)| *to)
}

/// A digit (or `@`, `$`) as the letter it stands for in leetspeak; `1` as `one`, i or l.
fn leet(c: char, one: char) -> Option<&'static str> {
    Some(match c {
        '0' => "o",
        '1' if one == 'l' => "l",
        '1' => "i",
        '3' => "e",
        '4' | '@' => "a",
        '5' | '$' => "s",
        '7' => "t",
        '8' => "b",
        '9' => "g",
        _ => return None,
    })
}

/// The longest run of digits read as letters: `sh1t`, `b00bs`; `Tim2455` is a name and a number.
const LEET_RUN: usize = 3;

#[derive(Clone, Copy, PartialEq)]
enum Piece {
    /// A letter folded, and whether it was a capital (camel case).
    Letter(&'static str, bool),
    /// A digit or `@`/`$`, as typed.
    Digit(char),
    Gap,
}

fn pieces(name: &str) -> Vec<Piece> {
    let piece = |c: char| match letter(c) {
        Some(l) => Piece::Letter(l, c.is_uppercase()),
        None if c.is_ascii_digit() || c == '@' || c == '$' => Piece::Digit(c),
        None => Piece::Gap,
    };
    name.nfkd().filter(|c| !is_combining_mark(*c)).map(piece).collect()
}

/// A name's folds: one, or two when a `1` reads as a letter (i and l).
pub fn fold(name: &str) -> Vec<Folded> {
    let pieces = pieces(name);
    let (first, one) = fold_with(&pieces, 'i');
    match one {
        true => vec![first, fold_with(&pieces, 'l').0],
        false => vec![first],
    }
}

/// The fold with `1` as `one`, and whether a `1` was read as a letter.
fn fold_with(pieces: &[Piece], one: char) -> (Folded, bool) {
    // A digit is a letter in a short run of digits that all stand for one, next to a letter.
    let mut read: Vec<Option<&str>> = vec![None; pieces.len()];
    let mut i = 0;
    while i < pieces.len() {
        if !matches!(pieces[i], Piece::Digit(_)) {
            i += 1;
            continue;
        }
        let start = i;
        while i < pieces.len() && matches!(pieces[i], Piece::Digit(_)) {
            i += 1;
        }
        let beside_letter = (start > 0 && matches!(pieces[start - 1], Piece::Letter(..)))
            || matches!(pieces.get(i), Some(Piece::Letter(..)));
        let mapped: Vec<Option<&str>> = pieces[start..i]
            .iter()
            .map(|p| match p {
                Piece::Digit(c) => leet(*c, one),
                _ => None,
            })
            .collect();
        if beside_letter && i - start <= LEET_RUN && mapped.iter().all(Option::is_some) {
            read[start..i].copy_from_slice(&mapped);
        }
    }
    let mut words = vec![String::new()];
    let (mut used_one, mut last_small) = (false, false);
    for (piece, reading) in pieces.iter().zip(&read) {
        match (piece, reading) {
            (Piece::Letter(l, capital), _) => {
                if *capital && last_small {
                    words.push(String::new());
                }
                words.last_mut().expect("one").push_str(l);
                last_small = !capital;
            }
            (Piece::Digit(c), Some(r)) => {
                used_one |= *c == '1';
                words.last_mut().expect("one").push_str(r);
                last_small = false;
            }
            _ => {
                words.push(String::new());
                last_small = false;
            }
        }
    }
    let words: Vec<String> = words.into_iter().filter(|w| !w.is_empty()).map(|w| w.replace("vv", "w")).collect();
    (Folded { joined: words.concat(), words: words.join("_") }, used_one)
}

/// A pattern folded as a name is, its letters only: `P0rn` → `porn`, `a55` → `ass` (every digit a letter).
pub fn fold_pattern(pattern: &str) -> String {
    let pieces: Vec<Piece> = pieces(pattern)
        .into_iter()
        .map(|p| match p {
            Piece::Digit(c) => leet(c, 'i').map_or(Piece::Gap, |l| Piece::Letter(l, false)),
            other => other,
        })
        .collect();
    fold_with(&pieces, 'i').0.joined
}

/// A folded pattern as a regular expression: each run of a letter matches a run at least as long.
fn body(folded: &str) -> String {
    let chars: Vec<char> = folded.chars().collect();
    let mut out = String::new();
    let mut i = 0;
    while i < chars.len() {
        let n = chars[i..].iter().take_while(|&&c| c == chars[i]).count();
        out.push(chars[i]);
        out.push_str(&if n == 1 { "+".into() } else { format!("{{{n},}}") });
        i += n;
    }
    out
}

// ---- matching ----

/// A rule ready to match: on the joined letters, and for a word on the words (its core in group 1).
struct Compiled {
    rule: Rule,
    joined: Regex,
    words: Option<Regex>,
}

/// The rules ready to match, and the allowed words that excuse what they find.
pub struct RuleSet {
    rules: Vec<Compiled>,
    allow: Vec<Regex>,
}

impl RuleSet {
    pub fn new(rules: &[Rule]) -> RuleSet {
        let mut set = RuleSet { rules: Vec::new(), allow: Vec::new() };
        let build = |re: String| Regex::new(&re).expect("letters only");
        for rule in rules.iter().filter(|r| !r.pattern.is_empty() && r.pattern.bytes().all(|b| b.is_ascii_lowercase()))
        {
            let core = body(&rule.pattern);
            match rule.kind {
                Kind::Allow => set.allow.push(build(core)),
                Kind::Contains => set.rules.push(Compiled { rule: rule.clone(), joined: build(core), words: None }),
                Kind::Word => set.rules.push(Compiled {
                    rule: rule.clone(),
                    joined: build(format!("^({core})$")),
                    words: Some(build(format!("(?:^|_)({core})(?:_|$)"))),
                }),
            }
        }
        set
    }

    pub fn len(&self) -> usize {
        self.rules.len() + self.allow.len()
    }

    pub fn is_empty(&self) -> bool {
        self.len() == 0
    }

    /// The first rule `name` matches, if any.
    pub fn check(&self, name: &str) -> Option<&Rule> {
        for folded in fold(name) {
            // Where the allowed words are in each text: found once, and only when a rule finds something.
            let mut allowed = [None, None];
            for compiled in &self.rules {
                let texts = [(Some(&compiled.joined), &folded.joined), (compiled.words.as_ref(), &folded.words)];
                for (n, (re, text)) in texts.into_iter().enumerate() {
                    let Some(re) = re.filter(|re| re.is_match(text)) else { continue };
                    if unexcused(re, text, allowed[n].get_or_insert_with(|| self.allowed(text))) {
                        return Some(&compiled.rule);
                    }
                }
            }
        }
        None
    }

    fn allowed(&self, text: &str) -> Vec<(usize, usize)> {
        self.allow.iter().flat_map(|allow| allow.find_iter(text).map(|m| (m.start(), m.end()))).collect()
    }
}

/// Whether `re` finds something in `text` that no allowed word's place around it excuses.
fn unexcused(re: &Regex, text: &str, allowed: &[(usize, usize)]) -> bool {
    let mut at = 0;
    while at <= text.len() {
        let Some(found) = re.captures_at(text, at) else { return false };
        let core = found.get(1).or_else(|| found.get(0)).expect("a match");
        if !allowed.iter().any(|&(start, end)| start <= core.start() && core.end() <= end) {
            return true;
        }
        // Folded text is ASCII: the next try starts a byte later, overlapping ones too.
        at = core.start() + 1;
    }
    false
}

// ---- the hub's copy ----

/// Each app's rules as last read, compiled: read again when they changed (`Db::name_rules_fingerprint`).
#[derive(Default)]
pub struct Cache(Mutex<std::collections::HashMap<String, (Fingerprint, Arc<RuleSet>)>>);

/// What tells that an app's rules changed (`Db::name_rules_fingerprint`).
pub type Fingerprint = (i64, i64, i64);

impl Cache {
    /// `app`'s rules: `rows` reads them, called only when `fingerprint` differs from the last.
    pub fn get(
        &self,
        app: &str,
        fingerprint: Fingerprint,
        rows: impl FnOnce() -> rusqlite::Result<Vec<Rule>>,
    ) -> rusqlite::Result<Arc<RuleSet>> {
        let mut apps = self.0.lock().unwrap_or_else(std::sync::PoisonError::into_inner);
        match apps.get(app) {
            Some((last, set)) if *last == fingerprint => Ok(set.clone()),
            _ => {
                let set = Arc::new(RuleSet::new(&rows()?));
                apps.insert(app.to_owned(), (fingerprint, set.clone()));
                Ok(set)
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn set(lines: &[&str]) -> RuleSet {
        RuleSet::new(&lines.iter().map(|l| Rule::parse(l, None).unwrap()).collect::<Vec<_>>())
    }

    #[test]
    fn folding_reads_leetspeak_case_and_separators() {
        let one = |name: &str| fold(name).remove(0);
        assert_eq!(one("P0rnAnime"), Folded { joined: "pornanime".into(), words: "porn_anime".into() });
        assert_eq!(one("pornanime").words, "pornanime");
        assert_eq!(one("p_o_r_n").joined, "porn");
        assert_eq!(one("sh1t").joined, "shit");
        assert_eq!(fold("sh1t")[1].joined, "shlt");
        assert_eq!(fold("Leo").len(), 1);
        assert_eq!(one("a55").joined, "ass");
        assert_eq!(one("B00BS").joined, "boobs");
        // A number stays a number: no word made of it.
        assert_eq!(one("Tim2455"), Folded { joined: "tim".into(), words: "tim".into() });
        assert_eq!(one("Anna1995").joined, "anna");
        assert_eq!(one("4ss").joined, "ass");
        assert_eq!(one("1234").joined, "");
        // Accents, ß and the letters that do not decompose.
        assert_eq!(one("Jürgen_Straße").words, "jurgen_strasse");
        assert_eq!(one("Søren").joined, "soren");
        assert_eq!(one("Łukasz").joined, "lukasz");
        assert_eq!(one("ＰＯＲＮ").joined, "porn");
        assert_eq!(one("vvhore").joined, "whore");
        // Emoji separate words.
        assert_eq!(one("porn🔥anime").words, "porn_anime");
        assert_eq!(one("McDonald").words, "mc_donald");
        assert_eq!(fold_pattern("P0rn"), "porn");
        assert_eq!(fold_pattern("a55"), "ass");
    }

    #[test]
    fn substring_rules_find_a_word_in_any_spelling() {
        let rules = set(&["porn", "fuck", "boob"]);
        for name in ["pornanime", "PornAnime", "p0rn", "P_O_R_N", "xxpornxx", "pooorn", "fuuuck", "FUCK_you", "b00b"] {
            assert!(rules.check(name).is_some(), "{name}");
        }
        for name in ["Bob", "Bobby", "popcorn", "Porto", "pork", "Leo", "f_u_n"] {
            assert!(rules.check(name).is_none(), "{name}");
        }
    }

    /// The Scunthorpe problem: short words as whole words only, allowed words where a pattern must be a substring.
    #[test]
    fn scunthorpe_cases_pass() {
        let rules = set(&[
            "=ass",
            "=anal",
            "=sex",
            "=sexy",
            "cunt",
            "rapist",
            "tits",
            "=cum",
            "+scunthorpe",
            "+therapist",
            "+titsworth",
        ]);
        for name in [
            "classic",
            "Bassam",
            "Hassan",
            "Scunthorpe",
            "Essex",
            "Sussex",
            "Middlesex",
            "analysis",
            "Analyst",
            "therapist",
            "the_therapist",
            "sextant",
            "Cassandra",
            "assistant",
            "Massimo",
            "Titsworth",
            "cumulus",
            "Cumberbatch",
            "Tim2455",
            "glass",
            "Sasha",
        ] {
            assert_eq!(rules.check(name), None, "{name}");
        }
        for name in [
            "ass",
            "kick_ass",
            "KickAss",
            "a_s_s",
            "a55",
            "sexy",
            "sexy_anna",
            "AnnaSexy",
            "s_e_x_y",
            "cunt",
            "xcuntx",
            "rapist",
            "anal",
            "anal_queen",
            "big_tits",
            "cum",
        ] {
            assert!(rules.check(name).is_some(), "{name}");
        }
    }

    #[test]
    fn a_rules_file_parses_with_groups_and_comments() {
        let text = "# comment\n[en]\nporn\n=ass   # a word\n\n[de]\nF1CK\n+scunthorpe\n";
        let rules = parse_file(text).unwrap();
        assert_eq!(rules.len(), 4);
        let by = |p: &str| rules.iter().find(|r| r.pattern == p).unwrap();
        assert_eq!((by("porn").kind, by("porn").reason.as_deref()), (Kind::Contains, Some("en")));
        assert_eq!((by("ass").kind, by("ass").reason.as_deref()), (Kind::Word, Some("en")));
        assert_eq!((by("fick").kind, by("fick").reason.as_deref()), (Kind::Contains, Some("de")));
        assert_eq!(by("scunthorpe").kind, Kind::Allow);
        assert_eq!(by("ass").line(), "=ass");
        assert!(parse_file("porn\n=_2_\n").unwrap_err().starts_with("line 2"));
        assert!(parse_file("+").is_err());
    }

    /// The seed list (`server/names/rules.txt`) refuses none of 1,580 common first names (US, Japanese in romaji,
    /// European, Arabic, Turkish, Indian, Vietnamese, Chinese, Korean), places and words (`test-names.txt`), and
    /// refuses names that hide its words.
    #[test]
    fn the_seed_list_refuses_bad_names_and_no_common_one() {
        let rules = parse_file(include_str!("../names/rules.txt")).unwrap();
        assert!(rules.len() > 250, "{}", rules.len());
        let set = RuleSet::new(&rules);
        let common: Vec<&str> = include_str!("../names/test-names.txt").lines().filter(|l| !l.is_empty()).collect();
        assert!(common.len() >= 1000, "{}", common.len());
        let refused: Vec<String> =
            common.iter().filter_map(|n| set.check(n).map(|r| format!("{n} ({})", r.line()))).collect();
        assert!(refused.is_empty(), "common names refused: {refused:?}");
        for name in [
            "pornanime",
            "PornAnime",
            "p0rn_anime",
            "xXpornXx",
            "FuckYou",
            "fuuuck",
            "n1gger",
            "sexy_anna",
            "KickAss",
            "hentai_lover",
            "oppai99",
            "chinpo",
            "OMANKO",
            "hurensohn",
            "Schlampe",
            "puta",
            "hijodeputa",
            "salope",
            "cazzo",
            "caralho",
            "kurwa",
            "orospu",
            "blyat",
            "onlyfans_girl",
            "hitler",
            "big_tits",
            "cumslut",
        ] {
            assert!(set.check(name).is_some(), "{name}");
        }
    }

    #[test]
    fn the_cache_reads_again_only_when_the_table_changed() {
        let cache = Cache::default();
        let mut reads = 0;
        let mut get = |fingerprint| {
            cache
                .get("yo", fingerprint, || {
                    reads += 1;
                    Ok(vec![Rule::parse("porn", None).unwrap()])
                })
                .unwrap()
        };
        assert!(get((1, 1, 1)).check("porn").is_some());
        get((1, 1, 1));
        get((2, 1, 1));
        drop(get);
        assert_eq!(reads, 2);
    }
}
