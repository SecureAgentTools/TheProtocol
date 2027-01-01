/** 92-FN: the skills of agents here that a task's title or text names, as whole words, so that the writer can ask for them with a tap. */
export function offeredSkills(skills: string[], title: string, spec: string, most = 8): string[] {
  const said = `${title}\n${spec}`.toLowerCase()
  if (!said.trim()) return []
  const letter = /[\p{L}\p{N}]/u
  const named = (skill: string): boolean => {
    for (let at = said.indexOf(skill); at >= 0; at = said.indexOf(skill, at + 1)) {
      if (!letter.test(said.charAt(at - 1)) && !letter.test(said.charAt(at + skill.length))) return true
    }
    return false
  }
  return skills.filter(named).slice(0, most)
}
