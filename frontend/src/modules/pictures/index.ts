import { current } from '../../chat/open'
import { told } from '../../chat/steps'
import type { Module } from '../../core/module'
import { settings } from '../../core/settings'
import { PictureView } from './view'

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
        run: ({ name }) => current.get()!.composer.write(`Change ${name}: `), // the model knows pictures by their names
      },
    ],
    toolView: [{ tools: ['create_image'], line: part => told(part, 'Making a picture', 'Made a picture', part.input.name), view: PictureView }],
  },
}
