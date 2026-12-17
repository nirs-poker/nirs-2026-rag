CREATE TABLE IF NOT EXISTS hands (
 id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
 chat_id BIGINT UNSIGNED NOT NULL,
 public_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 state JSON NOT NULL,
 created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
 UNIQUE KEY uq_hands_chat_public (chat_id, public_id),
 UNIQUE KEY uq_hands_chat_id (chat_id, id),
 FOREIGN KEY (chat_id) REFERENCES chats(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- A restart after ALTER TABLE must be safe if the migration version was not recorded yet.
SET @add_hand_id = IF(
 EXISTS (
  SELECT 1 FROM information_schema.COLUMNS
  WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'messages' AND COLUMN_NAME = 'hand_id'
 ),
 'DO 0',
 'ALTER TABLE messages
  ADD COLUMN hand_id BIGINT UNSIGNED NULL,
  ADD KEY ix_messages_chat_hand (chat_id, hand_id, id),
  ADD CONSTRAINT fk_messages_hand FOREIGN KEY (chat_id, hand_id)
   REFERENCES hands(chat_id, id) ON DELETE CASCADE'
);
PREPARE add_hand_id FROM @add_hand_id;
EXECUTE add_hand_id;
DEALLOCATE PREPARE add_hand_id;
