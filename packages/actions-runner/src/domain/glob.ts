export function compileGlobs(patterns: readonly string[], normalize?: (pattern: string) => string) {
  const rules = patterns.map((pattern) => {
    const exclude = pattern.startsWith("!")
    const body = exclude ? pattern.slice(1) : pattern
    const glob = normalize ? normalize(body) : body
    // Workflow rules consume one leading !. Any remaining ! is literal, even after path normalization.
    return { exclude, matcher: new Bun.Glob(glob.replace(/^!/, "\\!")) }
  })
  return (input: string) => rules.findLast((rule) => rule.matcher.match(input))?.exclude === false
}
