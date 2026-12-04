# Name rules: the seed list

[`rules.txt`](rules.txt) is the seed list of Oy's name rules ([`server/src/names.rs`](../src/names.rs)): words no new
username may hold. It is imported once into an app's reserved names (`oy names import rules.txt`, or the admin page's
Import rules) and kept there by the operator from then on (OPERATING.md, Name rules). The hub never reads this file.

[`test-names.txt`](test-names.txt) holds 1,580 common first names, places and words the list must never refuse (a
test, `names::tests::the_seed_list_refuses_bad_names_and_no_common_one`): the 700 most common US first names since
1950 (Social Security Administration data, public domain), Japanese given names and surnames in romaji, European,
Arabic, Turkish, Indian, Vietnamese, Chinese and Korean names, Scunthorpe cases (Scunthorpe, Essex, Bassam, classic,
analysis, therapist, cocktail, Matsushita, Yoshitaka, Junko).

## Attribution and license

`rules.txt` is a curated selection after the "List of Dirty, Naughty, Obscene and Otherwise Bad Words",
© 2012–2020 Shutterstock, Inc. and its contributors,
<https://github.com/LDNOOBW/List-of-Dirty-Naughty-Obscene-and-Otherwise-Bad-Words>, licensed under the Creative Commons Attribution 4.0 International License
(<https://creativecommons.org/licenses/by/4.0/>).

Changes made: entries picked from the English, German, Spanish, French, Italian, Portuguese, Dutch, Polish and
Turkish lists (phrases and the many ordinary words in some lists left out); folded to the matcher's form (lower case,
no accents or spaces); marked as whole words where a substring would refuse ordinary names or words; Japanese terms
written in romaji (the Japanese list is in kana and kanji, which usernames cannot hold); Russian and Arabic terms in
Latin transliteration, slurs and allowed words (exceptions) added. `rules.txt` is licensed under CC BY 4.0 as well.
