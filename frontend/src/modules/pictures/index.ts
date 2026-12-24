import { told } from '../../chat/steps'
import type { Module } from '../../core/module'
import { PictureView } from './view'

export const picturesModule: Module = {
  id: 'pictures',
  name: 'Pictures',
  about: 'Lets every model make and change pictures. The model that draws them is chosen under Models.',
  tools: ['create_image'],
  fills: {
    toolView: [{ tools: ['create_image'], line: part => told(part, 'Making a picture', 'Made a picture', part.input.name), view: PictureView }],
  },
}
