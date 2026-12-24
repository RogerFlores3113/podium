import { useData } from '../../api/data'
import { ago, many } from '../../core/format'
import { Link } from '../../core/router'
import { SidebarButton } from '../../shell/sidebar'
import { Button } from '../../ui/button'
import { MenuButton } from '../../ui/menu'
import { Nothing, Page, Problem, Row, Rows } from '../../ui/page'
import { create, itemsFor, projectPath } from './actions'

export function AllProjects() {
  const { data, error, again } = useData('GET /projects')
  return (
    <>
      <header className="bar">
        <SidebarButton />
      </header>
      <Page
        title="Projects"
        action={
          <Button kind="primary" onClick={() => void create()}>
            New project
          </Button>
        }
      >
        {error && !data && <Problem error={error} again={again} />}
        {data?.length === 0 && <Nothing>Chats that belong together, with instructions and files of their own.</Nothing>}
        {data && data.length > 0 && (
          <Rows label="Projects">
            {data.map(project => (
              <Row
                key={project.id}
                item
                title={
                  <Link to={projectPath(project.id)} className="row-link">
                    {project.name}
                  </Link>
                }
                note={[many(project.chats, 'chat'), project.files && many(project.files, 'file'), ago(project.updated_at)].filter(Boolean).join(' · ')}
              >
                <MenuButton small align="end" label={`Menu of ${project.name}`} items={() => itemsFor(project)} />
              </Row>
            ))}
          </Rows>
        )}
      </Page>
    </>
  )
}
