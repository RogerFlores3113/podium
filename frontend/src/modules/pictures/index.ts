import type { FileOut } from '../../api/schema'
import { current } from '../../chat/open'
import { told } from '../../chat/steps'
import { makeRoom } from '../../core/layout'
import type { Module, OpenChat, Picture } from '../../core/module'
import { settings } from '../../core/settings'
import { attachAgain } from '../files/attach'
import { PictureView } from './view'

/** Models find a picture by its name, so the message begins with it. One that they would not find comes along. */
function change({ name, file }: Picture): void {
  const { composer } = current.get()!
  if (file && !isInReach(file, composer.chat)) attachAgain(file, composer)
  makeRoom()
  composer.write(`Change ${name}: `)
}

/** In this chat, in its project, or kept for every chat. */
function isInReach({ chat_id, project_id }: FileOut, { id, state }: OpenChat): boolean {
  const { chat, start } = state.get()
  return chat_id ? chat_id === id : !project_id || project_id === (chat ?? start).project_id
}

export const picturesModule: Module = {
  id: 'pictures',
  name: 'Pictures',
  about: 'Lets every model make and change pictures. The model that draws them is chosen under Models.',
  tools: ['create_image'],
  fills: {
    pictureAction: [
      {
        id: 'change',
        name: 'Change this picture',
        icon: 'edit',
        order: 10,
        when: () => Boolean(settings()?.image_model && current.get()),
        run: change,
      },
    ],
    toolView: [{ tools: ['create_image'], line: part => told(part, 'Making a picture', 'Made a picture', part.input.name), view: PictureView }],
  },
}
