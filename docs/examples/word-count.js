// Shows under each reply how many words it has, and adds a command that counts those of the whole chat.
const words = message =>
  message.parts
    .filter(part => part.type === 'text')
    .flatMap(part => part.text.split(/\s+/))
    .filter(Boolean).length

export default ({ h, chat, toast }) => ({
  name: 'Word count',
  about: 'Shows how many words a reply has.',
  fills: {
    messageNote: [
      {
        id: 'word-count',
        view: ({ message }) => message.status === 'complete' && h('span', { className: 'muted small' }, `${words(message)} words`),
      },
    ],
    command: [
      {
        id: 'countWords',
        name: 'Count the words of this chat',
        when: () => chat()?.state.get().phase === 'ready',
        run() {
          const all = [...chat().state.get().messages.values()]
          toast(`${all.reduce((sum, message) => sum + words(message), 0)} words in ${all.length} messages`)
        },
      },
    ],
  },
})
