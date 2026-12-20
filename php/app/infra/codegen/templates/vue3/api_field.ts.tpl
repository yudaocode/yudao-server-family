<?php /* api.ts 里 TS 接口的一个字段（主表、子表共用）：$c 是当前字段 */ ?>
<?php if (($c->createOperation || $c->updateOperation)): ?>
<?php if ($c->isCollection): ?>
          <?= $c->javaField ?><?php if ($c->optionalInTs): ?>?<?php endif ?>: <?= $c->collectionTsType ?>; // <?= $c->columnComment ?><?= "\n" ?>
<?php elseif ((($c->javaTypeLower === 'long') || ($c->javaTypeLower === 'integer') || ($c->javaTypeLower === 'short') || ($c->javaTypeLower === 'double') || ($c->javaTypeLower === 'bigdecimal'))): ?>
          <?= $c->javaField ?><?php if ($c->optionalInTs): ?>?<?php endif ?>: number; // <?= $c->columnComment ?><?= "\n" ?>
<?php elseif ((($c->javaTypeLower === 'date') || ($c->javaTypeLower === 'localdate') || ($c->javaTypeLower === 'localdatetime'))): ?>
          <?= $c->javaField ?><?php if ($c->optionalInTs): ?>?<?php endif ?>: string | Dayjs; // <?= $c->columnComment ?><?= "\n" ?>
<?php else: ?>
          <?= $c->javaField ?><?php if ($c->optionalInTs): ?>?<?php endif ?>: <?= $c->javaTypeLower ?>; // <?= $c->columnComment ?><?= "\n" ?>
<?php endif ?>
<?php endif ?>
